#!/usr/bin/env python3
"""Helper for pi-session-mod: finds the active Pi JSONL session for a cwd (or most recent overall)
and returns a compact JSON payload of the latest turns, labels, and code blocks.

Why a helper? Herdr's readTextFile() caps at 1 MiB, whereas active Pi sessions can exceed 6 MiB.
This script streams the JSONL locally, resolves the active branch/labels, and outputs clean JSON
well under herdr.exec()'s 8 MiB stdout cap.
"""

import json
import os
import re
import sys
from pathlib import Path

FENCE_RE = re.compile(r"^([ \t]*)(`{3,}|~{3,})([^\n]*)\n([\s\S]*?)^\1\2[ \t]*$", re.MULTILINE)


def encode_cwd_dir(cwd: str) -> str:
    # Matches Pi's session directory naming: --<path-with-slashes-replaced-by-dashes>--
    cleaned = cwd.lstrip("/\\")
    cleaned = re.sub(r"[/\\:]", "-", cleaned)
    return f"--{cleaned}--"


def find_session_file(sessions_root: Path, cwd: str | None, explicit: str | None) -> Path | None:
    if explicit:
        p = Path(explicit).expanduser()
        if p.is_file():
            return p

    if not sessions_root.is_dir():
        return None

    candidates: list[Path] = []
    if cwd:
        encoded = sessions_root / encode_cwd_dir(cwd)
        if encoded.is_dir():
            candidates = list(encoded.glob("*.jsonl"))

    if not candidates:
        candidates = list(sessions_root.glob("*/*.jsonl"))

    if not candidates:
        return None

    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return candidates[0]


def list_recent_sessions(sessions_root: Path, limit: int = 12) -> list[dict]:
    if not sessions_root.is_dir():
        return []
    files = list(sessions_root.glob("*/*.jsonl"))
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    out = []
    for p in files[:limit]:
        st = p.stat()
        cwd = ""
        name = ""
        try:
            with p.open("r", encoding="utf-8", errors="replace") as f:
                first = f.readline()
                if first:
                    hdr = json.loads(first)
                    cwd = hdr.get("cwd", "")
        except Exception:
            pass
        out.append({
            "path": str(p),
            "folder": p.parent.name,
            "cwd": cwd,
            "name": name or p.stem.split("_", 1)[-1][:12],
            "mtime": int(st.st_mtime),
            "size": st.st_size,
        })
    return out


def split_markdown_and_code(text: str, code_counter_start: int) -> tuple[list[dict], int]:
    """Splits markdown into ordered segments: {"kind": "md", "text": ...} and {"kind": "code", ...}."""
    segments: list[dict] = []
    pos = 0
    counter = code_counter_start
    for m in FENCE_RE.finditer(text):
        before = text[pos : m.start()].strip()
        if before:
            segments.append({"kind": "md", "text": before})
        counter += 1
        info = (m.group(3) or "").strip()
        lang = info.split()[0] if info else "text"
        code = (m.group(4) or "").rstrip("\n")
        segments.append({
            "kind": "code",
            "index": counter,
            "lang": lang,
            "code": code,
            "lines": code.count("\n") + 1 if code else 0,
        })
        pos = m.end()
    after = text[pos:].strip()
    if after:
        segments.append({"kind": "md", "text": after})
    return segments, counter


def parse_session(path: Path, max_turns: int = 60) -> dict:
    st = path.stat()
    header: dict = {}
    session_name = ""
    labels: dict[str, str] = {}
    raw_entries: list[dict] = []

    with path.open("r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue
            t = obj.get("type")
            if t == "session":
                header = obj
            elif t == "session_info" and obj.get("name"):
                session_name = obj["name"]
            elif t == "label":
                tid = obj.get("targetId")
                if tid:
                    lbl = obj.get("label")
                    if lbl:
                        labels[tid] = lbl
                    else:
                        labels.pop(tid, None)
            elif t in ("message", "custom_message"):
                raw_entries.append(obj)

    # Pair toolResults with their toolCalls by toolCallId
    tool_results: dict[str, dict] = {}
    for e in raw_entries:
        if e.get("type") == "message":
            msg = e.get("message") or {}
            if msg.get("role") == "toolResult":
                cid = msg.get("toolCallId")
                content = msg.get("content") or []
                txt = "\n".join(
                    c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text"
                )
                tool_results[cid] = {
                    "id": e.get("id", ""),
                    "toolName": msg.get("toolName", "tool"),
                    "isError": bool(msg.get("isError", False)),
                    "text": txt[:16000] + ("\n… (truncated)" if len(txt) > 16000 else ""),
                    "lineCount": txt.count("\n") + 1 if txt else 0,
                }

    turns: list[dict] = []
    turn_num = 0
    code_counter = 0

    for e in raw_entries:
        eid = e.get("id", "")
        ts = e.get("timestamp", "")
        label = labels.get(eid)

        if e.get("type") == "message":
            msg = e.get("message") or {}
            role = msg.get("role")
            if role in ("system", "toolResult"):
                continue

            if role == "user":
                turn_num += 1
                c = msg.get("content")
                if isinstance(c, str):
                    text = c
                elif isinstance(c, list):
                    text = "\n".join(
                        b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text"
                    )
                else:
                    text = ""
                segments, code_counter = split_markdown_and_code(text, code_counter)
                turns.append({
                    "id": eid,
                    "turn": turn_num,
                    "role": "user",
                    "timestamp": ts,
                    "label": label,
                    "text": text,
                    "segments": segments,
                    "tools": [],
                })

            elif role == "assistant":
                content = msg.get("content") or []
                text_parts: list[str] = []
                thinking_parts: list[str] = []
                tools: list[dict] = []
                for b in content:
                    if not isinstance(b, dict):
                        continue
                    bt = b.get("type")
                    if bt == "text" and b.get("text"):
                        text_parts.append(b["text"])
                    elif bt == "thinking" and b.get("thinking"):
                        thinking_parts.append(b["thinking"])
                    elif bt == "toolCall":
                        cid = b.get("id", "")
                        tname = b.get("name", "tool")
                        args_obj = b.get("arguments")
                        args_str = json.dumps(args_obj, ensure_ascii=False) if args_obj is not None else ""
                        res = tool_results.get(cid)
                        tools.append({
                            "callId": cid or f"{eid}-{len(tools)}",
                            "name": tname,
                            "argsPreview": args_str[:140] + ("…" if len(args_str) > 140 else ""),
                            "argsFull": args_str[:4000],
                            "isError": res["isError"] if res else False,
                            "output": res["text"] if res else "(pending / no result)",
                            "lineCount": res["lineCount"] if res else 0,
                        })

                full_text = "\n\n".join(text_parts)
                if not full_text.strip() and not tools:
                    continue

                turn_num += 1
                segments, code_counter = split_markdown_and_code(full_text, code_counter)
                turns.append({
                    "id": eid,
                    "turn": turn_num,
                    "role": "assistant",
                    "model": msg.get("model", ""),
                    "timestamp": ts,
                    "label": label,
                    "text": full_text,
                    "thinking": "\n".join(thinking_parts)[:4000] if thinking_parts else "",
                    "segments": segments,
                    "tools": tools,
                })

    total_turns = len(turns)
    if max_turns > 0 and total_turns > max_turns:
        turns = turns[-max_turns:]

    return {
        "path": str(path),
        "dir": str(path.parent),
        "cwd": header.get("cwd", ""),
        "name": session_name or path.stem.split("_", 1)[-1][:12],
        "mtime": int(st.st_mtime),
        "size": st.st_size,
        "totalTurns": total_turns,
        "totalCodeBlocks": code_counter,
        "labelsCount": len(labels),
        "turns": turns,
    }


def main():
    args = sys.argv[1:]
    sessions_root = Path.home() / ".pi" / "agent" / "sessions"
    cwd = None
    explicit = None
    max_turns = 50
    mode = "read"

    i = 0
    while i < len(args):
        a = args[i]
        if a == "--cwd" and i + 1 < len(args):
            cwd = args[i + 1]
            i += 2
        elif a == "--file" and i + 1 < len(args):
            explicit = args[i + 1]
            i += 2
        elif a == "--max-turns" and i + 1 < len(args):
            max_turns = int(args[i + 1])
            i += 2
        elif a == "--list":
            mode = "list"
            i += 1
        else:
            i += 1

    if mode == "list":
        print(json.dumps({"sessions": list_recent_sessions(sessions_root)}, ensure_ascii=False))
        return

    target = find_session_file(sessions_root, cwd, explicit)
    if not target:
        print(json.dumps({"error": "No Pi session JSONL found under ~/.pi/agent/sessions"}))
        return

    data = parse_session(target, max_turns=max_turns)
    print(json.dumps(data, ensure_ascii=False))


if __name__ == "__main__":
    main()
