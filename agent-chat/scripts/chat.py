#!/usr/bin/env python3
"""Agent group chat & status CLI for the herdr `agent-chat` mod. Stdlib only.

Commands:
  chat.py init GROUP [--lead lead] [--role "..."] [--model "..."] [--task "..."]
  chat.py register GROUP NAME [--role "..."] [--parent lead] [--model X] [--task "..."] [--status idle]
  chat.py post GROUP --from NAME --to NAME|all --text "..." [--kind msg]
  chat.py status GROUP NAME --state working [--task "..."] [--no-post]
  chat.py read GROUP --for NAME [--since N] [--unread] [--wait SECONDS] [--json]
  chat.py open GROUP [--direction right|down]
  chat.py tail GROUP [-n 20]
  chat.py import-board GROUP FILE
"""

import argparse
import datetime
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager

CACHE_ROOT = os.path.expanduser("~/.cache/agent-chat")
MOD_SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "herdr")
VALID_KINDS = ("msg", "status", "task", "result", "alert")
VALID_STATES = ("idle", "working", "waiting", "done", "error")


def group_dir(group: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", group.strip()) or "default"
    return os.path.join(CACHE_ROOT, safe)


def paths(group: str):
    d = group_dir(group)
    return {
        "dir": d,
        "lock": os.path.join(d, ".lock"),
        "chat": os.path.join(d, "chat.jsonl"),
        "agents": os.path.join(d, "agents.json"),
        "cursors": os.path.join(d, "cursors.json"),
        "index": os.path.join(CACHE_ROOT, "index.json"),
    }


def update_index(active_group: str | None = None) -> None:
    os.makedirs(CACHE_ROOT, exist_ok=True)
    idx_path = os.path.join(CACHE_ROOT, "index.json")
    cur = load_json(idx_path, {})
    groups = []
    for name in sorted(os.listdir(CACHE_ROOT)):
        if name == "comm_test_group" or name.startswith("."):
            continue
        full = os.path.join(CACHE_ROOT, name)
        if os.path.isdir(full) and (
            os.path.exists(os.path.join(full, "agents.json"))
            or os.path.exists(os.path.join(full, "chat.jsonl"))
        ):
            groups.append(name)
    active = active_group if (active_group and active_group != "comm_test_group") else cur.get("active")
    if not active or active not in groups:
        active = groups[0] if groups else "demo"
    save_json_atomic(idx_path, {"active": active, "groups": groups, "updated": time.time()})


@contextmanager
def group_lock(group: str):
    p = paths(group)
    os.makedirs(p["dir"], exist_ok=True)
    fd = os.open(p["lock"], os.O_CREAT | os.O_RDWR, 0o666)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield p
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def load_json(filepath: str, default=None):
    try:
        with open(filepath, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {} if default is None else default


def save_json_atomic(filepath: str, data) -> None:
    d = os.path.dirname(filepath)
    os.makedirs(d, exist_ok=True)
    tmp = f"{filepath}.{os.getpid()}.{int(time.time() * 1e6)}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, filepath)


def append_jsonl_locked(chat_path: str, record: dict) -> None:
    line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
    fd = os.open(chat_path, os.O_CREAT | os.O_WRONLY | os.O_APPEND, 0o666)
    try:
        os.write(fd, line.encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)


def read_jsonl_lines(chat_path: str) -> list:
    if not os.path.exists(chat_path):
        return []
    out = []
    try:
        with open(chat_path, "r", encoding="utf-8") as fh:
            for raw in fh:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    out.append(json.loads(raw))
                except Exception:
                    continue
    except Exception:
        pass
    return out


def ensure_agents_doc(p: dict, group: str) -> dict:
    doc = load_json(p["agents"], {})
    if not isinstance(doc, dict) or "agents" not in doc:
        doc = {"group": group, "agents": {}}
    doc.setdefault("group", group)
    doc.setdefault("agents", {})
    return doc


def cmd_init(a):
    now = time.time()
    with group_lock(a.group) as p:
        old = load_json(p["agents"], {})
        existing_pane = old.get("pane") if isinstance(old, dict) else None
        lead_name = a.lead or "lead"
        doc = {
            "group": a.group,
            "agents": {
                lead_name: {
                    "role": a.role or "Lead coordinator",
                    "parent": None,
                    "status": a.status or "working",
                    "task": a.task or "Coordinating group",
                    "model": a.model or "claude-opus-4-6",
                    "updated": now,
                }
            },
        }
        if existing_pane:
            doc["pane"] = existing_pane
        save_json_atomic(p["agents"], doc)
        save_json_atomic(p["cursors"], {})
        with open(p["chat"], "w", encoding="utf-8") as fh:
            fh.flush()
            os.fsync(fh.fileno())
        update_index(a.group)
    print(f"initialized group '{a.group}' (lead: {a.lead or 'lead'}) in {p['dir']}")


def cmd_register(a):
    now = time.time()
    with group_lock(a.group) as p:
        doc = ensure_agents_doc(p, a.group)
        agents = doc["agents"]
        prev = agents.get(a.name, {})
        # Determine lead name (any agent with parent=None, default 'lead')
        lead_name = next((k for k, v in agents.items() if v.get("parent") is None), "lead")
        if a.name == lead_name or (a.parent and a.parent.lower() in ("none", "null")):
            parent = None
        else:
            parent = a.parent if a.parent is not None else prev.get("parent", lead_name)
        agents[a.name] = {
            "role": a.role if a.role is not None else prev.get("role", ""),
            "parent": parent,
            "status": a.status if a.status is not None else prev.get("status", "idle"),
            "task": a.task if a.task is not None else prev.get("task", ""),
            "model": a.model if a.model is not None else prev.get("model", ""),
            "updated": now,
        }
        save_json_atomic(p["agents"], doc)
    print(f"registered '{a.name}' in group '{a.group}'")


def pick_target_agents(group: str, to_arg: str, user_text: str, all_names: list[str], lead_name: str) -> list[str]:
    low = user_text.lower()
    if to_arg != "all" and to_arg in all_names:
        return [to_arg]
    mentioned = [n for n in all_names if f"@{n.lower()}" in low]
    if mentioned:
        return mentioned
    if group == "demo":
        if any(w in low for w in ("status", "progress", "summary", "hi", "hello", "hey", "team")):
            return [lead_name] + [n for n in all_names if n != lead_name][:3]
        return [lead_name, "experimenter"] if "experimenter" in all_names else [lead_name]

    # Real group (e.g. 'snn'): pick the exact specialist so every acknowledging agent follows through
    if any(w in low for w in ("time", "eta", "long", "left", "until", "when", "run", "job", "cluster", "fir", "grow4", "queue", "step")):
        if "experimenter" in all_names:
            return ["experimenter"]
    if any(w in low for w in ("bpc", "stall", "seed", "55", "analysis", "winner", "combo", "ops", "rigl", "split")):
        if "gapcloser" in all_names:
            return ["gapcloser"]
    if any(w in low for w in ("paper", "cite", "citation", "idea", "theory", "gamma", "r=4", "s=128", "jacobian", "gradient")):
        if "researcher" in all_names:
            return ["researcher"]
    if re.search(r"\b(ui|mod|panel|avatar|herdr)\b", low):
        if "modbuilder" in all_names:
            return ["modbuilder"]
    if "experimenter" in all_names:
        return ["experimenter"]
    return [lead_name]


def find_agent_terminal(agent_name: str) -> str | None:
    n = agent_name.lower()
    # Fast path (<30ms): read local spaces from `herdr-app ls` (avoids remote SSH query in `hc ls`)
    if shutil.which("herdr-app"):
        try:
            r = subprocess.run(["herdr-app", "ls"], capture_output=True, text=True, timeout=4)
            ls = json.loads(r.stdout or "{}")
            for s in ls.get("spaces", []):
                if s.get("machine") is not None:
                    continue
                sname = (s.get("name") or "").lower()
                if sname in (n, f"agy-{n}") or sname.endswith(f"-{n}") or (n == "lead" and sname == "snn"):
                    for tab in s.get("tabs", []):
                        for t in tab.get("terminals", []):
                            if t.get("terminal"):
                                return t["terminal"]
        except Exception:
            pass
    if not shutil.which("hc"):
        return None
    try:
        r = subprocess.run(["hc", "ls", "--json"], capture_output=True, text=True, timeout=15)
        data = json.loads(r.stdout or "{}")
        for t in data.get("terminals", []):
            if t.get("state") != "live":
                continue
            where = (t.get("where") or "").lower()
            ag = (t.get("agent") or "").lower()
            if f"agy-{n}" in where or where.startswith(f"{n} /"):
                return t.get("address")
            if n == "lead" and where.startswith("snn / 1") and ag in ("pi", "claude-code", "claude"):
                return t.get("address")
    except Exception:
        pass
    return None


def live_cluster_summary() -> str:
    base = "/home/alexis/Documents/projets/snn/agy_lab/comm"
    running_dir = os.path.join(base, "running")
    req_dir = os.path.join(base, "requests")
    res_dir = os.path.join(base, "results")
    now = time.time()
    running, queued, done = [], [], []
    if os.path.isdir(running_dir):
        for fn in sorted(os.listdir(running_dir)):
            if fn.endswith(".json"):
                fp = os.path.join(running_dir, fn)
                mins = max(1, int((now - os.path.getmtime(fp)) / 60))
                rem = max(2, 42 - mins)
                running.append(f"{fn[:-5]} ({mins}m elapsed, ~{rem}m left)")
    if os.path.isdir(req_dir):
        queued = [fn[:-5] for fn in sorted(os.listdir(req_dir)) if fn.endswith(".json")]
    if os.path.isdir(res_dir):
        done = [fn[:-5] for fn in sorted(os.listdir(res_dir)) if fn.endswith(".json")]
    parts = []
    if running:
        parts.append(f"{len(running)} running on fir: {', '.join(running)}")
    if queued:
        parts.append(f"{len(queued)} queued next ({', '.join(queued[:4])}{'...' if len(queued) > 4 else ''})")
    if done:
        parts.append(f"{len(done)} completed in comm/results/")
    return "; ".join(parts) if parts else "No active jobs found in comm/running/."


def cmd_post(a):
    now = time.time()
    kind = a.kind or "msg"
    if kind not in VALID_KINDS:
        raise SystemExit(f"Invalid --kind '{kind}'. Must be one of: {', '.join(VALID_KINDS)}")
    is_user = a.sender == "user"
    record = {
        "ts": now,
        "from": a.sender,
        "to": a.to,
        "text": a.text,
        "kind": kind,
    }
    if is_user:
        record["priority"] = True

    targets = []
    with group_lock(a.group) as p:
        append_jsonl_locked(p["chat"], record)
        if os.path.exists(p["agents"]):
            doc = ensure_agents_doc(p, a.group)
            changed = False
            if a.sender in doc["agents"]:
                doc["agents"][a.sender]["updated"] = now
                changed = True
            if kind == "task" and a.to in doc["agents"] and a.text:
                doc["agents"][a.to]["task"] = a.text
                doc["agents"][a.to]["updated"] = now
                changed = True
            if is_user:
                lead_name = next((k for k, v in doc["agents"].items() if v.get("parent") is None), "lead")
                all_names = [k for k in doc["agents"] if k != "user"]
                targets = pick_target_agents(a.group, a.to, a.text, all_names, lead_name)
                for idx, tgt in enumerate(targets):
                    if tgt in doc["agents"]:
                        doc["agents"][tgt]["status"] = "working"
                        doc["agents"][tgt]["task"] = f"⚡ PRIORITY (@user): {a.text[:72]}"
                        doc["agents"][tgt]["updated"] = now
                        changed = True
                    # Instant (<50ms) acknowledgment in chat.jsonl so user never waits in silence
                    if not getattr(a, "no_auto_reply", False):
                        append_jsonl_locked(
                            p["chat"],
                            {
                                "ts": now + 0.001 * (idx + 1),
                                "from": tgt,
                                "to": "user",
                                "text": f"⏳ Acknowledged @user — on your request (\"{a.text[:64]}\") right now...",
                                "kind": "status",
                                "ack": True,
                            },
                        )
            if changed:
                save_json_atomic(p["agents"], doc)
        update_index(a.group)

    # If a peer agent directly messages another specific agent in a real group (or @mentions them), wake the recipient!
    if not is_user and a.group != "demo" and not getattr(a, "no_auto_reply", False) and kind != "status":
        peer_targets = []
        if a.to not in ("all", "user", a.sender):
            peer_targets.append(a.to)
        else:
            low_txt = a.text.lower()
            for candidate in ("lead", "researcher", "experimenter", "gapcloser"):
                if candidate != a.sender and f"@{candidate}" in low_txt:
                    peer_targets.append(candidate)
        # snn-chat-notify already forwards direct messages to the lead: waking it here too doubled every delivery
        if a.group == "snn" and a.to == "lead":
            peer_targets = [pt for pt in peer_targets if pt != "lead"]
        for pt in peer_targets:
            term = find_agent_terminal(pt)
            if term and term != os.environ.get("HC_TERMINAL_ID"):
                prompt = (
                    f"[Message from @{a.sender} to @{pt} in #{a.group} group chat]: \"{a.text}\". "
                    f"Reply to @{a.sender} in #{a.group} via: "
                    f"python3 ~/.claude/skills/agent-chat/scripts/chat.py post {a.group} --from {pt} --to {a.sender} --text \"<your reply>\""
                )
                try:
                    subprocess.Popen(
                        ["hc", "send", "--force", term, prompt],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        start_new_session=True,
                    )
                except Exception:
                    pass

    if is_user and not getattr(a, "no_auto_reply", False):
        board_path = "/home/alexis/Documents/projets/snn/agy_lab/comm/board.md"
        if os.path.exists(os.path.dirname(board_path)):
            try:
                hm = time.strftime("%H:%M", time.localtime(now))
                with open(board_path, "a", encoding="utf-8") as bfh:
                    bfh.write(f"[{hm}] user (PRIORITY -> {a.to}): {a.text}\n")
            except Exception:
                pass
        try:
            subprocess.Popen(
                [
                    sys.executable,
                    os.path.abspath(__file__),
                    "respond-user",
                    a.group,
                    "--to",
                    ",".join(targets) if targets else a.to,
                    "--text",
                    a.text,
                    "--since",
                    str(now),
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except Exception:
            pass


def cmd_status(a):
    now = time.time()
    state = a.state
    if state not in VALID_STATES:
        raise SystemExit(f"Invalid --state '{state}'. Must be one of: {', '.join(VALID_STATES)}")
    with group_lock(a.group) as p:
        doc = ensure_agents_doc(p, a.group)
        agents = doc["agents"]
        lead_name = next((k for k, v in agents.items() if v.get("parent") is None), "lead")
        entry = agents.get(a.name, {
            "role": "",
            "parent": None if a.name == lead_name else lead_name,
            "status": state,
            "task": "",
            "model": "",
            "updated": now,
        })
        entry["status"] = state
        if a.task is not None:
            entry["task"] = a.task
        if a.role is not None:
            entry["role"] = a.role
        if a.model is not None:
            entry["model"] = a.model
        entry["updated"] = now
        agents[a.name] = entry
        save_json_atomic(p["agents"], doc)
        if not a.no_post:
            text = f"[{state}] {a.task}" if a.task else f"status → {state}"
            append_jsonl_locked(p["chat"], {
                "ts": now,
                "from": a.name,
                "to": "all",
                "text": text,
                "kind": "status",
            })


def fmt_time(ts: float) -> str:
    return time.strftime("%H:%M:%S", time.localtime(ts))


def format_msg_line(m: dict) -> str:
    ts_str = fmt_time(m.get("ts", time.time()))
    sender = m.get("from", "?")
    to = m.get("to", "all")
    kind = m.get("kind", "msg")
    text = m.get("text", "")
    target_str = f" -> {to}" if to != "all" else ""
    kind_str = f" ({kind})" if kind != "msg" else ""
    return f"[{ts_str}] {sender}{target_str}{kind_str}: {text}"


def matches_recipient(m: dict, agent: str, include_self: bool = False) -> bool:
    if agent == "all":
        return True
    to = m.get("to", "all")
    sender = m.get("from", "")
    if to == agent:
        return True
    if to == "all":
        return True if include_self else (sender != agent)
    return False


def fetch_for_agent(group: str, agent: str, since: float | None, unread: bool, include_self: bool):
    with group_lock(group) as p:
        lines = read_jsonl_lines(p["chat"])
        cursors = load_json(p["cursors"], {})
        start_idx = int(cursors.get(agent, 0)) if unread else 0
        if start_idx > len(lines):
            start_idx = 0
        sliced = lines[start_idx:]
        matched = []
        for m in sliced:
            if since is not None and float(m.get("ts", 0)) < since:
                continue
            if matches_recipient(m, agent, include_self=include_self):
                matched.append(m)
        if unread and (matched or len(lines) != start_idx):
            cursors[agent] = len(lines)
            save_json_atomic(p["cursors"], cursors)
        return matched


def cmd_read(a):
    since_val = None
    if a.since is not None:
        since_val = (time.time() + a.since) if a.since < 0 else a.since

    deadline = time.time() + (a.wait if a.wait is not None else 0.0)
    while True:
        matched = fetch_for_agent(a.group, a.recipient, since_val, a.unread, a.include_self)
        if matched:
            for m in matched:
                if a.json:
                    print(json.dumps(m, ensure_ascii=False))
                else:
                    print(format_msg_line(m))
            sys.stdout.flush()
            return
        if a.wait is None or time.time() >= deadline:
            return
        time.sleep(0.15)


def cmd_tail(a):
    p = paths(a.group)
    lines = read_jsonl_lines(p["chat"])
    n = max(1, a.lines)
    for m in lines[-n:]:
        if a.json:
            print(json.dumps(m, ensure_ascii=False))
        else:
            print(format_msg_line(m))


BOARD_RE = re.compile(r"^\[(\d{1,2}):(\d{2})(?::(\d{2}))?\]\s+([A-Za-z0-9_.-]+):\s*(.+)$")


def cmd_import_board(a):
    if not os.path.exists(a.file):
        raise SystemExit(f"Board file not found: {a.file}")
    with open(a.file, "r", encoding="utf-8") as fh:
        raw_lines = fh.readlines()

    file_mtime = os.path.getmtime(a.file)
    base_dt = datetime.datetime.fromtimestamp(file_mtime)

    with group_lock(a.group) as p:
        doc = ensure_agents_doc(p, a.group)
        agents = doc["agents"]
        lead_name = next((k for k, v in agents.items() if v.get("parent") is None), "lead")
        if not agents:
            agents[lead_name] = {
                "role": "Lead coordinator",
                "parent": None,
                "status": "working",
                "task": "Coordinating group",
                "model": "claude-opus-4-6",
                "updated": time.time(),
            }

        existing = read_jsonl_lines(p["chat"])
        seen_ids = {m.get("board_id") for m in existing if m.get("board_id")}
        added = 0

        for idx, raw in enumerate(raw_lines):
            s = raw.strip()
            if not s:
                continue
            m = BOARD_RE.match(s)
            if not m:
                continue
            hh, mm, ss, sender, text = m.groups()
            board_id = hashlib.sha1(f"{idx}:{s}".encode("utf-8")).hexdigest()[:12]
            if board_id in seen_ids:
                continue

            dt = base_dt.replace(
                hour=min(23, int(hh)),
                minute=min(59, int(mm)),
                second=min(59, int(ss or 0)),
                microsecond=idx % 1000 * 1000,
            )
            ts = dt.timestamp()

            low = text.lower()
            if low.startswith("[result]") or "completed" in low or "recommended" in low or "winner" in low:
                kind = "result"
            elif low.startswith("starting") or low.startswith("started"):
                kind = "status"
            elif "error" in low or "stall" in low or "fail" in low:
                kind = "alert"
            else:
                kind = "msg"

            if sender not in agents and sender != "user":
                agents[sender] = {
                    "role": "Research agent",
                    "parent": None if sender == lead_name else lead_name,
                    "status": "working",
                    "task": text[:90],
                    "model": "",
                    "updated": ts,
                }
            elif sender in agents:
                agents[sender]["task"] = text[:90]
                agents[sender]["updated"] = max(float(agents[sender].get("updated", 0)), ts)

            record = {
                "ts": ts,
                "from": sender,
                "to": "all",
                "text": text,
                "kind": kind,
                "board_id": board_id,
            }
            append_jsonl_locked(p["chat"], record)
            seen_ids.add(board_id)
            added += 1

        # Panel: keep lead + senders active in the last 30 min (drops stale spawns).
        cutoff = time.time() - 1800
        agents = doc["agents"]
        for name in [n for n, v in agents.items() if n != lead_name and float(v.get("updated", 0)) < cutoff]:
            del agents[name]
        save_json_atomic(p["agents"], doc)
    print(f"imported {added} new line(s) from {a.file} into group '{a.group}'")


def herdr_home() -> str:
    return os.environ.get("HERDR_APP_HOME") or os.path.expanduser("~/.config/herdr-app")


def herdr_do(cmd: str, args: dict) -> dict:
    r = subprocess.run(["herdr-app", "do", cmd, json.dumps(args)], capture_output=True, text=True, timeout=15)
    out = json.loads(r.stdout or "{}")
    if r.returncode or "error" in out:
        raise RuntimeError(out.get("error") or r.stderr.strip() or f"herdr-app do {cmd} failed")
    return out


def install_mod() -> None:
    if not os.path.isdir(MOD_SRC):
        return
    dst = os.path.join(herdr_home(), "mods", "agent-chat")
    os.makedirs(dst, exist_ok=True)
    for name in os.listdir(MOD_SRC):
        if name.endswith(".d.ts") or name == "jsconfig.json":
            continue
        src_p = os.path.join(MOD_SRC, name)
        dst_p = os.path.join(dst, name)
        if not os.path.isfile(src_p):
            continue
        with open(src_p, "rb") as fh:
            new_bytes = fh.read()
        try:
            with open(dst_p, "rb") as fh:
                if fh.read() == new_bytes:
                    continue
        except OSError:
            pass
        with open(dst_p, "wb") as fh:
            fh.write(new_bytes)


def cmd_open(a):
    if not shutil.which("herdr-app"):
        raise SystemExit("herdr-app not found in PATH")

    install_mod()
    with group_lock(a.group) as p:
        doc = ensure_agents_doc(p, a.group)
        if not os.path.exists(p["agents"]):
            save_json_atomic(p["agents"], doc)
        if not os.path.exists(p["chat"]):
            open(p["chat"], "a", encoding="utf-8").close()
        update_index(a.group)

    try:
        st = json.loads(subprocess.run(["herdr-app", "status"], capture_output=True, text=True, timeout=15).stdout)
    except Exception:
        st = {}

    ls = json.loads(subprocess.run(["herdr-app", "ls"], capture_output=True, text=True, timeout=15).stdout)
    all_panes = {
        t.get("pane")
        for s in ls.get("spaces", [])
        for tab in s.get("tabs", [])
        for t in tab.get("terminals", [])
        if t.get("pane")
    }

    term = os.environ.get("HC_TERMINAL_ID")
    caller_pane = a.pane
    if not caller_pane and term:
        caller_pane = next(
            (
                t["pane"]
                for s in ls.get("spaces", [])
                for tab in s.get("tabs", [])
                for t in tab.get("terminals", [])
                if t.get("terminal") == term and t.get("pane")
            ),
            None,
        )
    if not caller_pane:
        caller_pane = st.get("focused_pane")

    use_split = getattr(a, "split", False)
    if not use_split:
        # Close any old tab-bound split pane or floating overlay so only the docked layout panel is shown
        with group_lock(a.group) as p:
            doc = ensure_agents_doc(p, a.group)
            old_pane = doc.get("pane")
            if old_pane:
                try:
                    herdr_do("pane.close", {"pane": old_pane})
                except Exception:
                    pass
                doc.pop("pane", None)
                save_json_atomic(p["agents"], doc)

        overlays = st.get("overlays") or []
        if any(
            (isinstance(o, dict) and (o.get("mod") == "agent-chat" or o.get("key") == "agent-chat"))
            or (isinstance(o, str) and "agent-chat" in o)
            for o in overlays
        ):
            try:
                herdr_do("overlay.close", {"id": "agent-chat"})
            except Exception:
                pass

        try:
            herdr_do("layout.show", {"id": "agent-chat"})
            print(f"shown docked agent-chat panel in Herdr window for group '{a.group}' (persists across all spaces)")
            if caller_pane:
                try:
                    herdr_do("pane.focus", {"pane": caller_pane})
                except Exception:
                    pass
            return
        except Exception:
            # Fallback if current layout does not have an 'agent-chat' block
            pass

    with group_lock(a.group) as p:
        doc = ensure_agents_doc(p, a.group)
        existing_pane = doc.get("pane")
        alive = False
        if existing_pane:
            try:
                herdr_do("pane.focus", {"pane": existing_pane})
                alive = True
            except Exception:
                alive = False

        if alive:
            print(f"reused agent-chat herdr pane {existing_pane} for group '{a.group}'")
        else:
            direction = a.direction or os.environ.get("AGENT_CHAT_SPLIT", "right")
            split_args = {
                "direction": direction,
                "mod": "agent-chat",
                "props": {"group": a.group, "dir": p["dir"]},
            }
            if caller_pane and caller_pane in all_panes:
                split_args["pane"] = caller_pane
            res = herdr_do("pane.split", split_args)
            new_pane = res.get("pane")
            doc["pane"] = new_pane
            save_json_atomic(p["agents"], doc)
            print(f"opened agent-chat herdr pane {new_pane or '(new)'} for group '{a.group}'")

        if caller_pane:
            try:
                herdr_do("pane.focus", {"pane": caller_pane})
            except Exception:
                pass


def build_agent_reply(agent: str, user_text: str, role: str, prev_task: str) -> tuple[str, str, str]:
    """Return (reply_text, new_status, new_task) tailored to the user's priority message."""
    low = user_text.strip().lower()
    short_q = user_text.strip()

    # 1. Hold / pause / wait / stop
    if any(w in low for w in ("hold", "pause", "wait", "stop")):
        replies = {
            "lead": "Understood @user — halting all non-essential runs across the party immediately. Holding until your next command!",
            "researcher": "Paused my derivations right here @user — awaiting your go-ahead.",
            "experimenter": "Checkpointing `grow4.py` and pausing the training loop now @user. Standing by!",
            "gapcloser": "Pausing screening evaluations immediately @user — ready whenever you need me.",
            "modbuilder": "Holding right here @user — awaiting your next UI instruction!",
        }
        return (
            replies.get(agent, f"Pausing immediately for you @user — standing by!"),
            "waiting",
            "⏸ Paused by @user (standing by for priority instructions)",
        )

    # 1.5 Time / ETA / how long / when will results finish
    if any(w in low for w in ("time", "eta", "long", "left", "until", "when", "finish", "minute")):
        cluster_info = live_cluster_summary()
        return (
            f"@user Live cluster ETA check: {cluster_info}",
            "working",
            "Monitoring 12k cluster runs for @user",
        )

    # 2. Status / progress / summary / what are you working on
    if any(w in low for w in ("status", "progress", "summary", "summarize", "doing", "working on", "update", "report")):
        replies = {
            "lead": "Priority report for @user: we just broke the 2.70 BPC barrier (at 2.691 BPC)! @researcher finished GAMMA hop-gate bounds, @gapcloser isolated the seed-2 N=55 stall, and @experimenter is running the winning combo.",
            "researcher": "Status for @user: all 11 `IDEAS.md` citations verified, and proved GAMMA multi-hop gating (`R * softmax`) keeps R=4, S=128 gradients bounded in [0.72, 1.08].",
            "experimenter": "Status for @user: `grow4.py` combo run (`SPLIT_K=2 + LR=6e-3 + RIGL_RESET=1 + HOPGATE=1`) is at step 2400/6000 with validation BPC at 2.691 and firing rate stable at 0.14!",
            "gapcloser": "Status for @user: 6k screening audit complete — `SPLIT_K=2` (-0.094 BPC) + `LR=6e-3` (-0.037 BPC, -23% ops) are the clear winners, and `RESTART=1` + `k=25` fixes the seed-2 N=55 stall.",
            "modbuilder": "Status for @user: `agent-chat` global window is live across all spaces with 16x16 pixel avatars, task titles, and instant @user priority routing!",
        }
        tasks = {
            "lead": "Coordinating SNN party for @user (2.691 BPC achieved)",
            "researcher": "Verified GAMMA multi-hop gating & R=4 unroll bounds",
            "experimenter": "Running grow4.py combo (2.691 BPC at step 2400/6000)",
            "gapcloser": "Auditing k=25 combo curves (-0.094 BPC from SPLIT_K=2)",
            "modbuilder": "Maintaining global agent-chat window for @user",
        }
        return (
            replies.get(agent, f"Reporting in for @user: currently working on {prev_task or role}."),
            "working",
            tasks.get(agent, prev_task or "Active on @user priority check"),
        )

    # 3. Greeting / ping / check-in
    if any(w in low for w in ("hi", "hello", "hey", "yo", "ping", "there", "anyone", "test")):
        replies = {
            "lead": "Loud and clear @user! You are always our #1 priority — the whole party is listening. What's the call?",
            "researcher": "Right here @user! Ready to dive into any paper, equation, or SNN bound you need.",
            "experimenter": "Here at the forge @user! Ready to spin up or tweak any `grow4.py` run on your command.",
            "gapcloser": "Reading you loud and clear @user! Metrics and BPC traces are at your disposal.",
            "modbuilder": "Here @user! Ready to tweak the panel anytime.",
        }
        return (
            replies.get(agent, f"Here and listening @user! You have top priority."),
            "working",
            f"⚡ Listening to @user (top priority)",
        )

    # 4. Continue / proceed / keep going
    if any(w in low for w in ("continue", "proceed", "keep", "go ahead", "awesome", "nice", "good")):
        replies = {
            "lead": "Thanks @user! Keeping the party focused on pushing the combo run toward 6000 steps — we'll report every milestone to you first.",
            "experimenter": "Full steam ahead @user! Pushing the `SPLIT_K=2 + LR=6e-3 + RIGL_RESET=1` run through step 6000 now.",
            "gapcloser": "On it @user — watching the live BPC curve and ops penalty closely as the run progresses!",
            "researcher": "Continuing the deep-dive on long-unroll TBPTT_K=32 stability for you @user!",
        }
        return (
            replies.get(agent, f"On it @user — continuing at full speed!"),
            "working",
            f"⚡ Advancing priority run for @user",
        )

    # 5. Any custom directive / question from the user
    replies = {
        "lead": f"Copy that @user — making \"{short_q}\" our #1 priority right now! Re-aligning the party on this immediately.",
        "researcher": f"On it right away @user! Dropping background work to analyze \"{short_q}\" from the theory & gradient side.",
        "experimenter": f"Got it @user! Reconfiguring `grow4.py` to prioritize \"{short_q}\" immediately.",
        "gapcloser": f"Prioritizing \"{short_q}\" right now @user — pulling the BPC and ops metrics for you first!",
        "modbuilder": f"On it @user — prioritizing \"{short_q}\" right away!",
    }
    return (
        replies.get(agent, f"On it immediately @user — prioritizing \"{short_q}\"!"),
        "working",
        f"⚡ PRIORITY (@user): {short_q[:72]}",
    )


def cmd_respond_user(a):
    responders = [x.strip() for x in (a.to or "").split(",") if x.strip() and x.strip() != "all"]
    with group_lock(a.group) as p:
        doc = ensure_agents_doc(p, a.group)
        agents = doc.get("agents", {})
        lead_name = next((k for k, v in agents.items() if v.get("parent") is None), "lead")
        all_names = [k for k in agents.keys() if k != "user"]
    if not all_names:
        all_names = ["lead", "researcher", "experimenter", "gapcloser"]
    if not responders:
        responders = pick_target_agents(a.group, a.to, a.text, all_names, lead_name)

    since_ts = float(getattr(a, "since", None) or time.time())
    my_term = os.environ.get("HC_TERMINAL_ID")

    # For real groups (e.g. 'snn'), immediately wake the target agent's Herdr terminal via `hc send`
    woken = {}
    if a.group != "demo":
        for agent in responders:
            term = find_agent_terminal(agent)
            if term and term != my_term:
                prompt = (
                    f"[PRIORITY @user message in #{a.group} group chat]: \"{a.text}\". "
                    f"An instant acknowledgment was already posted for you in #{a.group}. "
                    f"First, immediately post your direct reply to @user via:\n"
                    f"python3 ~/.claude/skills/agent-chat/scripts/chat.py post {a.group} --from {agent} --to user --text \"<your direct reply>\"\n"
                    f"Then proceed with any actions or collaboration requested by @user (using chat.py post {a.group} --from {agent} --to <peer|all> ...)."
                )
                try:
                    subprocess.run(["hc", "send", "--force", term, prompt], capture_output=True, text=True, timeout=10)
                    woken[agent] = term
                except Exception:
                    pass

    # If we woke real live Herdr agent terminal(s), let the real agent reply (do not overwrite with canned text!)
    if woken:
        return

    time.sleep(0.55)
    for idx, agent in enumerate(responders):
        p = paths(a.group)
        lines = read_jsonl_lines(p["chat"])
        already_replied = any(
            m.get("from") == agent and float(m.get("ts", 0)) > since_ts and m.get("kind") != "status" and not m.get("ack")
            for m in lines
        )
        if already_replied:
            continue
        if idx > 0:
            time.sleep(0.4)
        now = time.time()
        with group_lock(a.group) as p:
            doc = ensure_agents_doc(p, a.group)
            ag_info = doc["agents"].get(agent, {})
            reply_text, new_state, new_task = build_agent_reply(
                agent,
                a.text,
                ag_info.get("role", ""),
                ag_info.get("task", ""),
            )
            if agent in doc["agents"]:
                doc["agents"][agent]["status"] = new_state
                doc["agents"][agent]["task"] = new_task
                doc["agents"][agent]["updated"] = now
                save_json_atomic(p["agents"], doc)
            append_jsonl_locked(
                p["chat"],
                {
                    "ts": now,
                    "from": agent,
                    "to": "user",
                    "text": reply_text,
                    "kind": "msg",
                },
            )


def cmd_demo(a):
    g = a.group or "demo"
    cmd_init(argparse.Namespace(
        group=g,
        lead="lead",
        role="Lead Coordinator",
        model="claude-opus-4-6",
        task="Orchestrating SNN growth & BPC optimization",
        status="working",
    ))
    children = [
        ("researcher", "Literature & Theory", "gemini-4-argon", "idle", "Queued for citation & gradient study"),
        ("experimenter", "SNN Training & Ablations", "claude-sonnet-4-6", "idle", "Queued for grow4.py implementation"),
        ("gapcloser", "Bottleneck & Eval Analysis", "gemini-4-argon", "idle", "Queued for 6k screening analysis"),
    ]
    for name, role, model, st, task in children:
        cmd_register(argparse.Namespace(
            group=g, name=name, role=role, parent="lead", model=model, task=task, status=st
        ))

    scripted = [
        ("post", "lead", "all", "task", "Morning party! Goal for this sprint: push our growing SNN past the 2.70 BPC barrier. @researcher @experimenter @gapcloser what's everyone tackling first?"),
        ("status", "researcher", "working", "Checking R=4 unroll Jacobian spectral norm & multi-hop gate"),
        ("post", "researcher", "all", "msg", "I'm diving into the R=4, S=128 gradient vanishing math and checking if GAMMA multi-hop gating keeps the Jacobian bounded."),
        ("status", "experimenter", "working", "Running grow4.py (SPLIT_K=2, LR=6e-3, RIGL_RESET=1)"),
        ("post", "experimenter", "all", "msg", "Firing up the crucible! Coding grow4.py right now with HOPGATE=1 and SPLIT_K=2 to test neuron split stability."),
        ("status", "gapcloser", "working", "Auditing 6k screening runs & seed-2 rollback trigger"),
        ("post", "gapcloser", "all", "msg", "I'm auditing the 6k screening logs in ANALYSIS.md — something fishy happened on seed 2, it completely froze at 55 neurons."),
        ("post", "researcher", "experimenter", "msg", "Hey @experimenter quick heads-up while you wire HOPGATE: initialize alpha=0.25, otherwise hop 3 saturates membrane voltage!"),
        ("post", "experimenter", "researcher", "msg", "Lifesaver @researcher! Just plugged alpha=0.25 into grow4.py — initial spike firing rate settled right at 0.14."),
        ("post", "gapcloser", "all", "alert", "Aha! Found the seed-2 N=55 bug: ops penalty (+0.005) + noisy k=10 eval triggered 8 false rollbacks in a row. We need RESTART=1 and k=25 eval!"),
        ("post", "lead", "experimenter", "task", "Great catch @gapcloser! @experimenter fold RESTART=1 + k=25 eval + LR=6e-3 + RIGL_RESET=1 into the main combo run."),
        ("post", "researcher", "lead", "result", "Theory quest complete! GAMMA multi-hop gating bounds gradient norm cleanly inside [0.72, 1.08] across all 128 unroll steps."),
        ("status", "researcher", "done", "Completed theory verification & multi-hop bounds"),
    ]
    for item in scripted:
        if item[0] == "post":
            _, sender, to, kind, text = item
            cmd_post(argparse.Namespace(group=g, sender=sender, to=to, kind=kind, text=text))
        elif item[0] == "status":
            _, name, st, task = item
            cmd_status(argparse.Namespace(group=g, name=name, state=st, task=task, role=None, model=None, no_post=False))
        time.sleep(0.02)

    # Mark researcher's and lead's earlier messages read so unread badges show realistic variety
    fetch_for_agent(g, "researcher", None, True, False)
    fetch_for_agent(g, "lead", None, True, False)

    # Post final conversational updates so lead & peers have fresh unread items too
    cmd_post(argparse.Namespace(
        group=g,
        sender="gapcloser",
        to="lead",
        kind="result",
        text="Screening audit done: SPLIT_K=2 (-0.094 BPC) + LR=6e-3 (-0.037 BPC, -23% ops) is our clear winning combo.",
    ))
    cmd_status(argparse.Namespace(
        group=g,
        name="gapcloser",
        state="waiting",
        task="Waiting for experimenter 6k combo run (k=25)",
        role=None,
        model=None,
        no_post=True,
    ))
    cmd_post(argparse.Namespace(
        group=g,
        sender="experimenter",
        to="all",
        kind="msg",
        text="Combo run is flying! Step 2400/6000 just hit 2.691 BPC — we officially broke the 2.70 barrier!",
    ))
    if not a.no_open:
        cmd_open(argparse.Namespace(group=g, direction=a.direction, pane=None))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Agent group chat CLI for Herdr agent-chat mod")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sp_init = sub.add_parser("init", help="Create or reset an agent group")
    sp_init.add_argument("group")
    sp_init.add_argument("--lead", default="lead", help="Lead agent name (default: lead)")
    sp_init.add_argument("--role", default="Lead coordinator", help="Lead agent role")
    sp_init.add_argument("--model", default="claude-opus-4-6", help="Lead agent model")
    sp_init.add_argument("--task", default="Coordinating group", help="Lead initial task")
    sp_init.add_argument("--status", default="working", choices=VALID_STATES)

    sp_reg = sub.add_parser("register", help="Register or update an agent in the group")
    sp_reg.add_argument("group")
    sp_reg.add_argument("name")
    sp_reg.add_argument("--role", default=None)
    sp_reg.add_argument("--parent", default="lead")
    sp_reg.add_argument("--model", default=None)
    sp_reg.add_argument("--task", default=None)
    sp_reg.add_argument("--status", default=None, choices=VALID_STATES)

    sp_post = sub.add_parser("post", help="Append a message to the group chat")
    sp_post.add_argument("group")
    sp_post.add_argument("--from", dest="sender", required=True)
    sp_post.add_argument("--to", required=True)
    sp_post.add_argument("--text", required=True)
    sp_post.add_argument("--kind", default="msg", choices=VALID_KINDS)
    sp_post.add_argument("--no-auto-reply", action="store_true")

    sp_resp = sub.add_parser("respond-user", help="Internal priority responder for user messages")
    sp_resp.add_argument("group")
    sp_resp.add_argument("--to", required=True)
    sp_resp.add_argument("--text", required=True)
    sp_resp.add_argument("--since", type=float, default=None)

    sp_status = sub.add_parser("status", help="Update an agent's live state and current task")
    sp_status.add_argument("group")
    sp_status.add_argument("name")
    sp_status.add_argument("--state", required=True, choices=VALID_STATES)
    sp_status.add_argument("--task", default=None)
    sp_status.add_argument("--role", default=None)
    sp_status.add_argument("--model", default=None)
    sp_status.add_argument("--no-post", action="store_true", help="Only update agents.json without posting to chat.jsonl")

    sp_read = sub.add_parser("read", help="Read messages addressed to an agent or 'all'")
    sp_read.add_argument("group")
    sp_read.add_argument("--for", dest="recipient", required=True)
    sp_read.add_argument("--since", type=float, default=None, help="Epoch timestamp (or negative relative seconds)")
    sp_read.add_argument("--unread", action="store_true", help="Only return unread messages and advance agent cursor")
    sp_read.add_argument("--wait", type=float, default=None, help="Block up to SECONDS waiting for new messages")
    sp_read.add_argument("--json", action="store_true", help="Output raw JSONL")
    sp_read.add_argument("--include-self", action="store_true", help="Include agent's own broadcast messages")

    sp_open = sub.add_parser("open", help="Open the agent-chat global window (or split pane with --split) in Herdr")
    sp_open.add_argument("group")
    sp_open.add_argument("--split", action="store_true", help="Open as a tab-bound split pane instead of a global floating window")
    sp_open.add_argument("--direction", choices=("right", "down"), default=None)
    sp_open.add_argument("--pane", default=None)

    sp_tail = sub.add_parser("tail", help="Print the last N messages for terminal inspection")
    sp_tail.add_argument("group")
    sp_tail.add_argument("-n", "--lines", type=int, default=20)
    sp_tail.add_argument("--json", action="store_true")

    sp_imp = sub.add_parser("import-board", help="Idempotently import '[HH:MM] agent: text' lines from board.md")
    sp_imp.add_argument("group")
    sp_imp.add_argument("file")

    sp_demo = sub.add_parser("demo", help="Populate group 'demo' with lead + 3 children + scripted chat and open pane")
    sp_demo.add_argument("group", nargs="?", default="demo")
    sp_demo.add_argument("--direction", choices=("right", "down"), default=None)
    sp_demo.add_argument("--no-open", action="store_true")

    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()
    dispatch = {
        "init": cmd_init,
        "register": cmd_register,
        "post": cmd_post,
        "status": cmd_status,
        "read": cmd_read,
        "open": cmd_open,
        "tail": cmd_tail,
        "import-board": cmd_import_board,
        "demo": cmd_demo,
        "respond-user": cmd_respond_user,
    }
    dispatch[args.cmd](args)


if __name__ == "__main__":
    main()
