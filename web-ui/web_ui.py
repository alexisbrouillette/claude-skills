#!/usr/bin/env python3
"""Agent mission control (redesigned): Village home + mobile-first & desktop web app. Stdlib server + vendored static libs.
Listens on the Tailscale IP only. Token cookie auth. Writes: chat post + message to lead terminal.
Run: python3 web_ui.py   (env WEB_UI_BIND, WEB_UI_PORT; token is auto-generated in token.txt next to this file)"""
import threading, json, os, re, subprocess, sys, time, secrets, threading, mimetypes
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http import cookies
from urllib.parse import urlparse, parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.realpath(os.path.join(HERE, "static"))
LEARN_DIR = os.path.realpath(os.path.join(HERE, "learn"))
COMM = os.path.dirname(HERE)
LEARN_DIST_DIR = os.path.realpath(os.path.join(COMM, "learn_app", "dist"))
DIGESTS_DIR = os.path.realpath(os.path.join(COMM, "learn", "digests"))
CHATROOT = os.path.expanduser("~/.cache/agent-chat")
CHATDIR = os.path.join(CHATROOT, "main")
PROJECTS_JSON = os.path.join(HERE, "projects.json")
def valid_group(g): return bool(re.fullmatch(r"[A-Za-z0-9_-]{1,32}", g or ""))
def gdir(g): return os.path.join(CHATROOT, g if valid_group(g) else "main")
def projects():
    """Projects = chat groups. projects.json adds a title/folder; every dir in ~/.cache/agent-chat with chat.jsonl or agents.json is listed."""
    meta = read_json(PROJECTS_JSON, {}) or {}
    names = []
    try:
        for n in sorted(os.listdir(CHATROOT)):
            if valid_group(n) and n != "demo" and os.path.isdir(os.path.join(CHATROOT, n)): names.append(n)
    except Exception: pass
    if "main" not in names: names.insert(0, "main")
    out = []
    for n in names:
        m = meta.get(n, {}); ag = agents(n)
        out.append({"id": n, "title": m.get("title") or n, "folder": m.get("folder", ""), "agents": len(ag), "dash": n == "main"})
    out.sort(key=lambda x: (x["id"] != "main", x["id"]))
    return out
CHAT_PY = os.path.expanduser("~/.claude/skills/agent-chat/scripts/chat.py")
BIND = os.environ.get("WEB_UI_BIND", "127.0.0.1")
PORT = int(os.environ.get("WEB_UI_PORT", "8788"))
LEAD_TERM_NAME = os.environ.get("LEAD_NAME", "lead-wsl").lower()
LEAD_TERMINAL = os.environ.get("LEAD_TERMINAL", "")
TOKEN_FILE = os.path.join(HERE, "token.txt")
if not os.path.exists(TOKEN_FILE):
    open(TOKEN_FILE, "w").write(secrets.token_urlsafe(18))
    os.chmod(TOKEN_FILE, 0o600)
TOKEN = open(TOKEN_FILE).read().strip()
HC = os.path.expanduser("~/.local/bin/hc")

_MIME = {
    ".html": "text/html; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".md": "text/markdown; charset=utf-8",
}

_cache = {}; _busy = set(); _lk = threading.Lock()
def _refresh(key, fn):
    try: val = fn()
    except Exception as e: val = {"error": str(e)[:200]}
    _cache[key] = (time.time(), val)
    with _lk: _busy.discard(key)
def cached(key, ttl, fn):
    """Never block a request on a slow source: serve the last value and refresh in the background."""
    now = time.time(); v = _cache.get(key)
    if v is None:
        _refresh(key, fn); return _cache[key][1]
    if now - v[0] >= ttl:
        with _lk:
            if key not in _busy:
                _busy.add(key); threading.Thread(target=_refresh, args=(key, fn), daemon=True).start()
    return v[1]

def read_json(p, default=None):
    try: return json.load(open(p))
    except Exception: return default

def jobs():
    d = read_json(os.path.join(COMM, "jobs.json"), {})
    c = d.get("cluster", {}) or {}
    out = {"updated": d.get("updated"), "login_needed": d.get("login_needed"), "clusters": {}, "queue": c.get("queue_counts"),
           "batches": c.get("batches", []), "finished": (c.get("finished_recent") or [])[:12]}
    for a in c.get("allocs", []) + [x for x in c.get("all_jobs", []) if x.get("state") == "PENDING"]:
        h = a.get("cluster") or a.get("host") or "?"
        cl = out["clusters"].setdefault(h, {"jobs": []})
        if any(j["id"] == a.get("id") for j in cl["jobs"]): continue
        cl["jobs"].append({k: a.get(k) for k in ("id", "name", "state", "node", "elapsed", "limit", "time_left", "reason", "tasks", "task_counts")})
    return out

def chat(n=80, group="main"):
    rows = []
    try:
        with open(os.path.join(gdir(group), "chat.jsonl"), "rb") as f:
            f.seek(0, 2); size = f.tell(); f.seek(max(0, size - 300000))
            for line in f.read().decode("utf8", "ignore").splitlines()[1:]:
                try: rows.append(json.loads(line))
                except Exception: pass
    except Exception: pass
    for r in rows: r["text"] = (r.get("text") or "")[:1500]
    return rows[-n:]

SESS_DIR = os.path.expanduser("~/.pi/agent/sessions/--REPLACE-WITH-YOUR-PROJECT-DIR--")
def lead_conv(n=400):
    import glob, datetime
    fs = glob.glob(os.path.join(SESS_DIR, "*.jsonl"))
    if not fs: return []
    f = max(fs, key=os.path.getmtime); rows = []
    with open(f, "rb") as fh:
        fh.seek(0, 2); size = fh.tell(); fh.seek(max(0, size - 6000000))
        lines = fh.read().decode("utf8", "ignore").splitlines()[1:]
    for line in lines:
        try: d = json.loads(line)
        except Exception: continue
        m = d.get("message") or {}; role = m.get("role"); c = m.get("content")
        if role not in ("user", "assistant") or not isinstance(c, list): continue
        text = "\n".join(b.get("text", "") for b in c if b.get("type") == "text").strip()
        if not text or text.startswith(("[from User via web]", "[chat-notify]")): continue
        try: ts = datetime.datetime.fromisoformat(d["timestamp"].replace("Z", "+00:00")).timestamp()
        except Exception: continue
        rows.append({"ts": ts, "from": "lead" if role == "assistant" else "user", "to": "user" if role == "assistant" else "lead",
                     "text": text[:6000], "kind": "msg", "src": "session"})
    return rows[-n:]

_LASTUSER = [None]
def activity(n=120):
    import glob, datetime
    fs = glob.glob(os.path.join(SESS_DIR, "*.jsonl"))
    if not fs: return []
    f = max(fs, key=os.path.getmtime); steps = []; pend = {}; turn = 0
    with open(f, "rb") as fh:
        fh.seek(0, 2); size = fh.tell(); fh.seek(max(0, size - 1500000))
        lines = fh.read().decode("utf8", "ignore").splitlines()[1:]
    for line in lines:
        try: d = json.loads(line)
        except Exception: continue
        m = d.get("message") or {}; c = m.get("content"); role = m.get("role")
        if not isinstance(c, list): continue
        try: ts = datetime.datetime.fromisoformat(d["timestamp"].replace("Z", "+00:00")).timestamp()
        except Exception: continue
        if role == "user": turn += 1; _LASTUSER[0] = ts
        elif role == "assistant":
            for bl in c:
                if bl.get("type") == "toolCall":
                    a = bl.get("arguments") or {}
                    st = {"ts": ts, "turn": turn, "name": bl.get("name"), "cmd": str(a.get("command") or a.get("path") or a.get("task") or json.dumps(a))[:1500], "out": None, "err": False, "done": False}
                    steps.append(st); pend[bl.get("id")] = st
        elif role == "toolResult":
            st = pend.pop(m.get("toolCallId"), None)
            if st is None: continue
            st["out"] = "".join(x.get("text", "") for x in c if x.get("type") == "text").strip()[:1800]
            st["err"] = bool(m.get("isError")); st["done"] = True; st["end"] = ts
    return steps[-n:]

def lead_status():
    st = lead_state(); act = cached("act", 2, activity) or []; conv = cached("conv", 3, lead_conv) or []
    now = time.time(); out = {"state": st, "now": now}
    out["turn_start"] = _LASTUSER[0]
    pend = [a for a in act if not a.get("done")]
    last_ts = max([a.get("end") or a["ts"] for a in act] or [0])
    if st == "working":
        if pend:
            a = pend[-1]; out["doing"] = {"name": a["name"], "text": a["cmd"].split("\n")[0][:140], "since": a["ts"]}
            out["stuck"] = now - a["ts"] > 600
            out["stuck_why"] = "one command has been running for %d min" % ((now - a["ts"]) // 60) if out["stuck"] else None
        else:
            out["doing"] = {"name": "thinking", "text": "reading results / writing the next step", "since": last_ts}
            out["stuck"] = now - last_ts > 300
            out["stuck_why"] = "no step for %d min" % ((now - last_ts) // 60) if out["stuck"] else None
    out["last_event"] = last_ts
    cl = (read_json(os.path.join(COMM, "truth.json"), {}) or {}).get("clusters", {})
    runs = []
    for h, c in cl.items():
        for r in (c.get("runs") or []) if "error" not in c else []:
            if r.get("state") == "running": runs.append({"cluster": h, "id": r["id"], "step": r.get("step"), "total": r.get("total"), "bpc": r.get("bpc"), "eta_s": r.get("eta_s")})
    out["runs"] = runs
    out["stalled"] = [{"cluster": h, "id": r["id"]} for h, c in cl.items() if "error" not in c for r in c.get("runs", []) if r.get("state") == "stalled"]
    out["login_down"] = [h for h, c in cl.items() if "error" in c]
    return out

def find_lead_terminal(terms=None):
    tlist = terms if isinstance(terms, list) else (terminals() or [])
    for t in tlist:
        if (t.get("name") or "").strip().lower() == LEAD_TERM_NAME:
            return t
    if LEAD_TERMINAL:
        for t in tlist:
            if t.get("address") == LEAD_TERMINAL:
                return t
    return None

def lead_state():
    t = find_lead_terminal()
    return (t.get("status") or "?") if t else "?"

def agents(group="main"):
    d = read_json(os.path.join(gdir(group), "agents.json"), {}) or {}
    return d.get("agents", {})

def terminals():
    r = subprocess.run([HC, "ls", "--json"], capture_output=True, text=True, timeout=10)
    d = json.loads(r.stdout)
    return [{"address": t["address"], "name": t.get("name"), "agent": t.get("agent"), "status": t.get("status"), "where": t.get("where")} for t in d.get("terminals", [])]

def peek(addr):
    ok = {t["address"] for t in (terminals() or [])} if isinstance(terminals(), list) else set()
    if addr not in ok or not re.fullmatch(r"[A-Za-z0-9_./-]{1,64}", addr): return "terminal not found"
    r = subprocess.run([HC, "read", addr], capture_output=True, text=True, timeout=10)
    return "\n".join(r.stdout.splitlines()[-40:])[-4000:]

_CLAUDE_Q = {"t": 0, "rows": []}

def status():
    s = {"host": os.uname().nodename, "time": time.time()}
    try:
        socks = os.listdir(os.path.expanduser("~/.ssh/sockets"))
        s["sockets"] = sorted(x.split("@")[-1].split(".")[0] for x in socks)
    except Exception: s["sockets"] = []
    s["quota"] = []
    try:
        r = subprocess.run(["python3", os.path.expanduser("~/.config/herdr-app/mods/usage/usage.py"), "agy"], capture_output=True, text=True, timeout=25)
        rows = json.loads(r.stdout).get("rows", [])
        s["quota"] += [{"label": ("Agy " + x["label"] if "Claude and GPT" in x["label"] else x["label"]), "used": x["used"], "resets_at": x.get("resets_at")} for x in rows if "Gemini" in x["label"] or "Claude and GPT" in x["label"]]
    except Exception: pass
    try:
        now = time.time()
        if now - _CLAUDE_Q["t"] > 120:
            _CLAUDE_Q["t"] = now
            rc = subprocess.run([os.path.expanduser("~/.claude/skills/herdr-usage/usage/usage.sh")], capture_output=True, text=True, timeout=130)
            rows = json.loads(rc.stdout).get("rows", [])
            if rows: _CLAUDE_Q["rows"] = [{"label": "Claude " + x["label"], "used": x["used"], "resets_at": x.get("resets_at")} for x in rows]
        s["quota"] += _CLAUDE_Q["rows"]
    except Exception: s["quota"] += _CLAUDE_Q["rows"]
    return s

def post_chat(to, text, group="main"):
    if not valid_group(group): return {"error": "bad project"}
    text = text.strip()[:2000]
    if not text: return {"error": "empty"}
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", to): return {"error": "bad recipient"}
    subprocess.run(["python3", CHAT_PY, "post", group, "--from", "user", "--to", to, "--text", text, "--no-auto-reply"], capture_output=True, text=True, timeout=15)
    if to in ("lead", "all"): threading.Thread(target=wake_lead, args=(group, text), daemon=True).start()
    return {"ok": True}

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]")
_SECRET_RE = re.compile(r"(?i)(token|key|password|secret|cookie|bearer|k=[A-Za-z0-9_-]{8,})")
_CHROME_RE = re.compile(r"(^([─━═\-]{5,}|>\s*$|\?\s*for shortcuts|esc to cancel|└\s*Tip:|◆\s*UI|↑\d|🏷|~/|auto\s*·|\(anthropic\)|\(github-copilot\))|<hc\b)")
_AGY_BULLET_RE = re.compile(r"^[●•▪▸▶⠿⡿⣟⣯⣷⣾⣽⣻⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏]+\s*(.+)")
_PI_TOOL_RE = re.compile(r"^(read|bash|edit|write|grep|find|ls|ENOENT:|✓|✗|\$)\b", re.I)
_PROG_RE = re.compile(r"(?i)(?:step\s+(\d+\s*/\s*\d+)|(?:^|[\s(\[])(\d{1,6}\s*/\s*\d{1,6})(?:[\s)\],.]|$)|(\b\d{1,3}(?:\.\d+)?%))")

def _humanize_action(s):
    if not s: return ""
    lo = s.lower()
    if lo.startswith("thought for"): return "Thinking…"
    if lo.startswith("running (") or lo.startswith("ran (") or lo.startswith("[") and "python3 " in lo:
        if "chat.py" in lo: return "Updating team chat"
        if "smoke.sh" in lo or "run_tests" in lo: return "Running tests"
        if "systemctl" in lo: return "Reloading service"
        return "Running command…"
    if lo.startswith("explored "): return s.split("(")[0].strip()
    if lo.startswith("edited ") or lo.startswith("created "): return s.split("(")[0].strip()
    if lo.startswith("waiting for"): return s[:80]
    return s[:90]

_FEED_RING = {}
_FEED_SEEN = {}
_FEED_LK = threading.Lock()

def _clean_feed_line(raw):
    s = _ANSI_RE.sub("", raw).strip()
    if not s or len(s) < 3: return None
    if _CHROME_RE.search(s): return None
    if _SECRET_RE.search(s): return None
    s = re.sub(r"\s*\(ctrl\+o to expand\)\s*$", "", s)
    s = re.sub(r"\s+", " ", s)
    return s[:160]

def _parse_term_actions(raw_text, is_agy):
    lines = raw_text.splitlines()[-35:]
    out = []
    for raw in lines:
        s = _clean_feed_line(raw)
        if not s: continue
        m = _AGY_BULLET_RE.match(s)
        if m:
            act = m.group(1).strip()
            act = re.sub(r"\s+\d+s$", "", act).strip()
            if act and not _SECRET_RE.search(act):
                out.append(act[:160])
            continue
        if re.match(r"^(Thought for\b|Waiting for\b|Ran\b|Running\b|Explored\b|Edited\b|Created\b|Read\b|Searched\b)", s, re.I):
            act = re.sub(r"\s+\d+s$", "", s).strip()
            if act: out.append(act[:160])
            continue
        if not is_agy and (_PI_TOOL_RE.match(s) or (12 <= len(s) <= 130 and not s.startswith("-"))):
            out.append(s[:160])
    return out[-15:]

def _extract_progress(lines):
    for s in reversed(lines):
        for m in _PROG_RE.finditer(s):
            if m.group(1): return "step " + re.sub(r"\s+", "", m.group(1))
            if m.group(2):
                a, b = [int(x) for x in m.group(2).replace(" ", "").split("/")]
                if 0 <= a <= b and 2 <= b <= 1000000:
                    return f"{a}/{b}"
            if m.group(3): return m.group(3)
    return None

def _short_words(s, n=8):
    w = re.sub(r"^(\[done\]|done\s*:\s*)", "", (s or "").strip(), flags=re.I).split()
    return " ".join(w[:n]) + ("…" if len(w) > n else "")

def _map_term_agent(t, known_agents):
    name = (t.get("name") or "").strip().lower()
    if name == LEAD_TERM_NAME or (LEAD_TERMINAL and t.get("address") == LEAD_TERMINAL and name == ""): return "lead"
    if name in ("debugger", "researcher", "runner", "designer") or name in known_agents: return name
    return None

def new_project(name, folder):
    name = (name or "").strip().lower().replace(" ", "-")
    if not valid_group(name) or len(name) > 24 or name in ("demo",): return {"error": "name: letters, digits, - or _ (max 24)"}
    if os.path.isdir(gdir(name)) and name != "main": return {"error": "exists"}
    folder = (folder or "").strip()[:200]
    if folder:
        folder = os.path.expanduser(folder)
        if not os.path.isdir(folder): return {"error": "folder not found"}
    else:
        folder = os.path.expanduser("~/projects/" + name)
        os.makedirs(folder, exist_ok=True)
    r = subprocess.run(["python3", CHAT_PY, "init", name, "--lead", "lead", "--role", "project lead", "--status", "idle", "--task", "waiting for you"], capture_output=True, text=True, timeout=20)
    if r.returncode != 0: return {"error": (r.stderr or "init failed")[:150]}
    meta = read_json(PROJECTS_JSON, {}) or {}
    meta[name] = {"title": name, "folder": folder}
    tmp = PROJECTS_JSON + ".tmp"; json.dump(meta, open(tmp, "w")); os.replace(tmp, PROJECTS_JSON)
    _cache.pop("projects", None)
    started = spawn_lead(name, folder)
    return {"ok": True, "id": name, "agent": started}

PROJECT_LEAD_MODEL = os.environ.get("HERDR_PROJECT_MODEL", "gpt-4.1")
def spawn_lead(name, folder):
    chat = CHAT_PY
    prompt = (f"You are the lead agent of a NEW project called '{name}' in Herdr. Your working folder is {folder} (empty or existing). "
        f"The user (the user) talks to you ONLY through the group chat #{name}; his messages arrive here prefixed [PRIORITY @user message]. "
        f"Reply with: python3 {chat} post {name} --from lead --to user --text '...'. Set state with: python3 {chat} status {name} lead --state working|waiting|idle --task '...'. "
        f"FIRST ACTION NOW: post a short friendly message to the user asking, in at most 4 short questions: what the project is about and its goal; "
        f"whether code must be cloned from git (and the URL) or started from scratch; which language/tools it uses; and how he wants you to work (autonomy, what to ask before acting). "
        f"Then wait for the answer (python3 {chat} read {name} --for lead --unread --wait 60), do the setup he asks (git clone into {folder}, create files, write a short PROJECT.md in {folder} summarising the project), and report back. "
        f"Rules: keep messages short and plain (the user reads on a phone), stay inside {folder}, never touch ~/.config/herdr-app or ~/.claude/skills, no rm -rf, no git reset --hard/clean, no sudo, no cluster ssh. Be honest about failures.")
    env = dict(os.environ); env["PATH"] = os.path.expanduser("~/.local/node/bin:~/.local/bin:") .replace("~", os.path.expanduser("~")) + env.get("PATH", "")
    try:
        r = subprocess.run([HC, "run", "--bg", "--no-parent", "--name", "lead-" + name, "--cwd", folder, "pi", "--provider", "github-copilot", "--model", PROJECT_LEAD_MODEL, "--name", "lead-" + name, prompt],
                           capture_output=True, text=True, timeout=20, env=env)
        return (r.stdout.strip() or r.stderr.strip())[:80] or "started"
    except Exception as e:
        return "failed: " + str(e)[:60]

def wake_lead(group, text):
    if group == "main": return
    try:
        terms = terminals()
        t = next((x for x in terms if (x.get("name") or "").lower() == "lead-" + group), None)
        if not t: return
        msg = (f"[PRIORITY @user message in #{group} group chat]: \"{text}\". Reply to the user with: "
               f"python3 {CHAT_PY} post {group} --from lead --to user --text \"<reply>\"")
        subprocess.run([HC, "send", "--force", t["address"], msg], capture_output=True, text=True, timeout=10)
    except Exception:
        pass

def build_feed(group="main"):
    now = time.time()
    ag_info = cached("agents:" + group, 3, lambda: agents(group)) or {}
    terms = cached("term", 3, terminals) or []
    agent_states = {}
    for n, a in ag_info.items():
        st_name = a.get("status") or "idle"
        task_txt = (a.get("task") or "").strip()
        upd = float(a.get("updated") or 0)
        done_line = ("done: " + _short_words(task_txt, 8)) if (st_name == "done" and task_txt) else None
        agent_states[n] = {
            "status": st_name, "terminal": None, "task": task_txt[:140],
            "status_ts": upd, "last_action": None, "last_action_ts": 0.0,
            "progress": None, "last_msg_ts": 0.0, "done_line": done_line,
            "prefer_term": False, "stale": False,
        }

    term_map = {}
    for t in (terms if isinstance(terms, list) else []):
        ag = _map_term_agent(t, ag_info)
        if not ag: continue
        term_map[ag] = t
        st = agent_states.setdefault(ag, {
            "status": "idle", "terminal": t["address"], "task": "",
            "status_ts": 0.0, "last_action": None, "last_action_ts": 0.0,
            "progress": None, "last_msg_ts": 0.0, "done_line": None,
            "prefer_term": False, "stale": False,
        })
        st["terminal"] = t["address"]
        if t.get("status"):
            st["status"] = t["status"]

    # Source 2: poll live agent terminals into per-agent 300-event ring buffers
    for ag, t in term_map.items():
        try:
            r = subprocess.run([HC, "read", t["address"]], capture_output=True, text=True, timeout=6)
            parsed = _parse_term_actions(r.stdout, (t.get("agent") or "") == "antigravity")
        except Exception:
            parsed = []
        with _FEED_LK:
            ring = _FEED_RING.setdefault(ag, deque(maxlen=300))
            prev = _FEED_SEEN.get(ag, [])
            overlap = 0
            for k in range(min(len(prev), len(parsed)), 0, -1):
                if prev[-k:] == parsed[:k]:
                    overlap = k
                    break
            new_lines = parsed[overlap:]
            base_ts = now - max(0, len(new_lines) - 1) * 0.05
            for idx, line in enumerate(new_lines):
                if ring and ring[-1]["text"] == line and (now - ring[-1]["ts"]) < 15:
                    continue
                ring.append({"ts": base_ts + idx * 0.05, "agent": ag, "to": None, "kind": "term", "text": line})
            _FEED_SEEN[ag] = parsed
            last_ev = ring[-1] if ring else None
        st = agent_states[ag]
        if parsed:
            st["progress"] = _extract_progress(parsed)
        if last_ev:
            st["last_action"] = last_ev["text"][:100]
            st["last_action_ts"] = float(last_ev["ts"])

    # Source 1: chat.jsonl status updates + agent->agent messages (to != lead/user)
    chat_events = []
    for m in (cached("chatf:" + group, 2, lambda: chat(140, group)) or []):
        frm = m.get("from") or "?"
        to = m.get("to") or ""
        kind = m.get("kind") or "msg"
        mts = float(m.get("ts") or now)
        txt = (m.get("text") or "").strip().replace("\n", " ")
        if not txt or _SECRET_RE.search(txt): continue
        if frm in agent_states:
            if mts > agent_states[frm]["last_msg_ts"]:
                agent_states[frm]["last_msg_ts"] = mts
            if kind == "result" and agent_states[frm]["status"] == "done" and not agent_states[frm]["done_line"]:
                agent_states[frm]["done_line"] = "done: " + _short_words(txt, 8)
            elif re.match(r"(?i)^done\s*:", txt):
                agent_states[frm]["done_line"] = "done: " + _short_words(txt, 8)
        if kind == "status":
            chat_events.append({"ts": mts, "agent": frm, "to": None, "kind": "status", "text": txt[:180]})
        elif frm != "user" and to not in ("lead", "user", ""):
            chat_events.append({"ts": mts, "agent": frm, "to": to, "kind": "msg", "text": txt[:220]})

    # Prefer terminal when status is older than terminal activity; flag stale (>10m with no change)
    for ag, st in agent_states.items():
        if st["last_action_ts"] > st["status_ts"] and st["last_action"]:
            st["prefer_term"] = True
        st["action_clean"] = _humanize_action(st["last_action"])
        latest_ts = max(st["status_ts"], st["last_action_ts"], st["last_msg_ts"])
        st["stale"] = (st["status"] == "working") and latest_ts > 0 and ((now - latest_ts) > 600)

    with _FEED_LK:
        term_events = [ev for ring in _FEED_RING.values() for ev in ring]

    merged = sorted(chat_events + term_events, key=lambda x: x["ts"])[-300:]
    collapsed = []
    for ev in merged:
        if collapsed and collapsed[-1]["agent"] == ev["agent"] and collapsed[-1]["to"] == ev["to"] and collapsed[-1]["text"] == ev["text"]:
            collapsed[-1]["count"] += 1
            collapsed[-1]["ts"] = ev["ts"]
        else:
            collapsed.append({**ev, "count": 1})

    return {"now": now, "agents": agent_states, "events": collapsed[-200:]}

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _authed(self):
        c = cookies.SimpleCookie(self.headers.get("Cookie", ""))
        return "k" in c and secrets.compare_digest(c["k"].value, TOKEN)
    def _send(self, code, body, ctype="application/json", extra=None, cache="no-store"):
        b = body if isinstance(body, bytes) else body.encode()
        self.send_response(code)
        ct = ctype if (";" in ctype or ctype.startswith("image/")) else ctype + "; charset=utf-8"
        self.send_header("Content-Type", ct)
        self.send_header("Cache-Control", cache)
        self.send_header("Content-Length", str(len(b)))
        for k, v in (extra or {}).items(): self.send_header(k, v)
        self.end_headers(); self.wfile.write(b)
    def _serve_dir(self, base_dir, relpath, cache="public, max-age=86400"):
        rel = relpath.lstrip("/")
        if not rel or rel.endswith("/"):
            rel = rel + "index.html"
        full = os.path.realpath(os.path.join(base_dir, rel))
        if os.path.isdir(full):
            full = os.path.realpath(os.path.join(full, "index.html"))
        if not (full == base_dir or full.startswith(base_dir + os.sep)) or not os.path.isfile(full):
            return self._send(404, "not found", "text/plain")
        ext = os.path.splitext(full)[1].lower()
        ctype = _MIME.get(ext) or mimetypes.guess_type(full)[0] or "application/octet-stream"
        with open(full, "rb") as fh:
            data = fh.read()
        return self._send(200, data, ctype, cache=cache)
    def do_GET(self):
        u = urlparse(self.path); q = parse_qs(u.query)
        if "k" in q and secrets.compare_digest(q["k"][0], TOKEN):
            return self._send(302, "", "text/plain", {"Location": u.path, "Set-Cookie": f"k={TOKEN}; Path=/; Max-Age=31536000; HttpOnly; SameSite=Strict"})
        if not self._authed(): return self._send(401, "<h3>Locked. Open the link with ?k=TOKEN once.</h3>", "text/html")
        if u.path.startswith("/static/"): return self._serve_dir(STATIC_DIR, u.path[len("/static/"):], cache="public, max-age=86400")
        if u.path == "/learn": return self._send(302, "", "text/plain", {"Location": "/learn/"})
        if u.path.startswith("/learn/digests/"): return self._serve_dir(DIGESTS_DIR, u.path[len("/learn/digests/"):], cache="no-store")
        if u.path.startswith("/learn/lessons/") or u.path in ("/learn/manifest.json", "/learn/README.md"):
            return self._serve_dir(LEARN_DIR, u.path[len("/learn/"):], cache="no-store")
        if u.path.startswith("/learn/"): return self._serve_dir(LEARN_DIST_DIR, u.path[len("/learn/"):], cache="no-store")
        if u.path == "/learn_old": return self._send(302, "", "text/plain", {"Location": "/learn_old/"})
        if u.path.startswith("/learn_old/digests/"): return self._serve_dir(DIGESTS_DIR, u.path[len("/learn_old/digests/"):], cache="no-store")
        if u.path.startswith("/learn_old/"): return self._serve_dir(LEARN_DIR, u.path[len("/learn_old/"):], cache="no-store")
        if u.path in ("/", "/index.html"): return self._send(200, PAGE, "text/html")
        if u.path == "/api/state":
            sg = (q.get("p", ["main"])[0] or "main")
            if not valid_group(sg): sg = "main"
            st = {"jobs": cached("jobs", 3, jobs), "chat": cached("chat:" + sg, 2, lambda: chat(80, sg)), "agents": cached("agents:" + sg, 3, lambda: agents(sg)),
                  "lstat": cached("lstat", 2, lead_status), "truth": cached("truth", 3, lambda: read_json(os.path.join(COMM, "truth.json"), {})), "terminals": cached("term", 5, terminals), "lead": cached("leadst", 2, lead_state), "conv": cached("conv", 3, lead_conv), "act": cached("act", 2, activity), "status": cached("status", 60, status), "now": time.time()}
            return self._send(200, json.dumps(st, default=str))
        if u.path == "/api/peek": return self._send(200, json.dumps({"text": peek(q.get("a", [""])[0])}))
        if u.path == "/api/projects": return self._send(200, json.dumps(cached("projects", 3, projects), default=str))
        if u.path == "/api/feed":
            g = (q.get("p", ["main"])[0] or "main")
            if not valid_group(g): g = "main"
            return self._send(200, json.dumps(cached("feed:" + g, 2, lambda: build_feed(g)), default=str))
        self._send(404, "not found", "text/plain")
    def do_POST(self):
        if not self._authed(): return self._send(401, "{}")
        n = min(int(self.headers.get("Content-Length", 0)), 10000)
        try: d = json.loads(self.rfile.read(n))
        except Exception: return self._send(400, "{}")
        if self.path == "/api/newproject":
            return self._send(200, json.dumps(new_project(str(d.get("name", "")), str(d.get("folder", "")))))
        if self.path == "/api/post":
            g = str(d.get("project") or "main")
            _cache.pop("chat:" + g, None); _cache.pop("chatf:" + g, None); _cache.pop("feed:" + g, None)
            return self._send(200, json.dumps(post_chat(str(d.get("to", "lead")), str(d.get("text", "")), g)))
        self._send(404, "{}")

PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover,interactive-widget=resizes-content">
<meta name="theme-color" content="#0c0f14">
<title>Herdr</title>
<link rel="stylesheet" href="/static/uPlot.min.css">
<style>
:root{
  --bg:#0c0f14;
  --surface-1:#131820;
  --surface-2:#1a212c;
  --surface-3:#222b38;
  --line:rgba(255,255,255,0.08);
  --line-strong:rgba(255,255,255,0.14);
  --tx:#e8edf5;
  --tx-2:#9aa6b8;
  --tx-3:#687487;
  --acc:#5ea0ff;
  --acc-soft:rgba(94,160,255,0.13);
  --acc-border:rgba(94,160,255,0.34);
  --ok:#3ec97f;
  --warn:#e3ad42;
  --bad:#e0635c;
  --done:#4da888;
  --r-sm:8px;
  --r-md:12px;
  --r-lg:16px;
  --shadow:0 2px 8px rgba(0,0,0,0.28), inset 0 1px 0 rgba(255,255,255,0.03);
  --mono:ui-monospace,'SFMono-Regular',Menlo,Consolas,'Liberation Mono',monospace;
  --sans:system-ui,-apple-system,'Segoe UI',Roboto,Inter,sans-serif;
}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{margin:0;padding:0;background:var(--bg);color:var(--tx);font:400 16px/1.55 var(--sans);-webkit-font-smoothing:antialiased;overflow-x:clip;max-width:100%}
body{min-height:100dvh;padding-bottom:calc(84px + env(safe-area-inset-bottom))}
body.has-compose{padding-bottom:calc(168px + env(safe-area-inset-bottom))}
body.kb-open{padding-bottom:calc(max(var(--kb, 0px), env(keyboard-inset-height, 0px)) + 88px)}
body.kb-open nav{display:none}

.mono{font-family:var(--mono);font-variant-numeric:tabular-nums}
.sub{color:var(--tx-2);font-size:14px;line-height:1.48}
.micro{color:var(--tx-3);font-size:13px;line-height:1.38}
.row{display:flex;justify-content:space-between;align-items:center;gap:12px}
.px{image-rendering:pixelated;image-rendering:crisp-edges}

/* Status Dots */
.dot{display:inline-block;width:8px;height:8px;border-radius:50%;flex-shrink:0;background:var(--tx-3)}
.dot.ok,.dot.running{background:var(--ok);box-shadow:0 0 0 3px rgba(62,201,127,0.16)}
.dot.warn,.dot.queued{background:var(--warn);box-shadow:0 0 0 3px rgba(227,173,66,0.14)}
.dot.done{background:var(--done)}
.dot.bad,.dot.failed{background:var(--bad);box-shadow:0 0 0 3px rgba(224,99,92,0.16)}
.pulse{animation:pu 1.8s ease-in-out infinite}
@keyframes pu{0%,100%{opacity:1}50%{opacity:.38}}

/* Header */
header{
  position:sticky;top:0;z-index:20;
  background:rgba(12,15,20,0.88);
  backdrop-filter:blur(14px);-webkit-backdrop-filter:blur(14px);
  border-bottom:1px solid var(--line);
}
.hdr-in{max-width:1360px;margin:0 auto;padding:10px 16px 0}
.hdr-top{display:flex;justify-content:space-between;align-items:center;gap:10px;margin-bottom:8px}
.brand{display:flex;align-items:center;gap:8px;min-width:0}
.brand-mark{
  width:28px;height:28px;border-radius:8px;background:var(--acc-soft);
  border:1px solid var(--acc-border);color:var(--acc);
  display:inline-flex;align-items:center;justify-content:center;flex-shrink:0;
}
h1{font-size:18px;font-weight:650;letter-spacing:-0.015em;margin:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.hdr-meta{display:flex;align-items:center;gap:8px;flex-shrink:0;position:relative}
.bell-btn{
  position:relative;display:inline-flex;align-items:center;justify-content:center;
  min-width:40px;min-height:40px;padding:6px 10px;border-radius:99px;
  background:var(--surface-1);border:1px solid var(--line);color:var(--tx-2);
  cursor:pointer;transition:border-color .15s ease, color .15s ease;
}
.bell-btn:hover,.bell-btn.on{border-color:var(--acc-border);color:var(--acc)}
.bell-badge{
  margin-left:5px;padding:1px 7px;border-radius:99px;
  background:var(--acc);color:#061121;font-family:var(--mono);
  font-size:13px;font-weight:700;line-height:1.25;
}
.bell-panel{
  position:fixed;top:64px;right:12px;z-index:42;
  width:min(440px, calc(100vw - 24px));max-height:min(72dvh, 540px);
  background:rgba(19,24,32,0.98);border:1px solid var(--line-strong);
  border-radius:var(--r-lg);box-shadow:0 14px 36px rgba(0,0,0,0.6);
  backdrop-filter:blur(14px);display:flex;flex-direction:column;overflow:hidden;
}
.bell-hd{
  padding:12px 14px;border-bottom:1px solid var(--line);
  display:flex;justify-content:space-between;align-items:center;gap:8px;
  background:rgba(12,15,20,0.55);flex:0 0 auto;
}
.bell-list{overflow-y:auto;padding:10px 12px;display:flex;flex-direction:column;gap:8px}
.bell-item{
  padding:10px 12px;border-radius:var(--r-md);
  background:var(--surface-2);border:1px solid var(--line);
  font-size:14px;line-height:1.45;color:var(--tx-2);
  display:flex;flex-direction:column;gap:6px;
}
.bell-item.batch{background:var(--acc-soft);border-color:var(--acc-border);color:var(--tx)}
.age-tag{font-size:13px;color:var(--tx-3);font-family:var(--mono);font-variant-numeric:tabular-nums}
.warn-pill{
  display:inline-flex;align-items:center;gap:5px;
  font-size:13px;color:#f3c474;background:rgba(227,173,66,0.12);
  border:1px solid rgba(227,173,66,0.28);border-radius:99px;padding:4px 10px;
}
.warn-pill.err{color:#f29e99;background:rgba(224,99,92,0.12);border-color:rgba(224,99,92,0.28)}

.pills{display:flex;gap:8px;flex-wrap:wrap;padding-bottom:10px}
.pill{
  display:inline-flex;align-items:center;gap:6px;min-height:40px;
  font-size:13.5px;line-height:1.2;padding:6px 12px;border-radius:99px;
  background:var(--surface-1);border:1px solid var(--line);color:var(--tx-2);
  white-space:nowrap;cursor:pointer;transition:border-color .15s ease;
}
.pill:hover{border-color:var(--line-strong)}
.pill .cnt{font-family:var(--mono);font-variant-numeric:tabular-nums;color:var(--tx);font-weight:600}

.sbar-wrap{border-top:1px solid var(--line);background:rgba(19,24,32,0.58)}
.sbar{
  max-width:1360px;margin:0 auto;padding:10px 16px;
  display:flex;flex-direction:column;gap:6px;cursor:pointer;
}
.sbar .l1{display:flex;justify-content:space-between;align-items:center;gap:8px;font-size:15px}
.sbar .l1-left{display:flex;align-items:center;gap:8px;min-width:0}
.sbar .l2{color:var(--tx-2);font-size:14px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.sbar-runs{display:grid;grid-template-columns:1fr;gap:6px}
.sbar-run{display:flex;flex-direction:column;gap:4px}
.sbar-run-top{display:flex;justify-content:space-between;align-items:center;gap:8px;font-size:13px;color:var(--tx-2)}
.sbar-run-id{color:var(--tx);font-family:var(--mono);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.mini{height:4px;background:var(--surface-3);border-radius:99px;overflow:hidden}
.mini i{display:block;height:100%;background:var(--acc);border-radius:99px;transition:width .35s ease}

/* Main */
main{max-width:1360px;margin:0 auto;padding:16px 16px 0}
.chat-layout{display:block}
.chat-main{min-width:0;display:flex;flex-direction:column}
.mini-village-aside{display:none;margin-bottom:14px}
.mini-village-aside.mob-open{display:block}
.mob-v-toggle{display:inline-flex;align-items:center;gap:5px}

/* Mini Village Panel (Desktop sticky sidebar & mobile toggle) */
.mv-stack{display:flex;flex-direction:column;gap:12px;contain:layout}
.mv-card{
  background:var(--surface-1);border:1px solid var(--line);border-radius:var(--r-lg);
  box-shadow:var(--shadow);overflow:hidden;flex:0 0 auto;contain:layout;
}
.mv-hd{
  padding:10px 14px;border-bottom:1px solid var(--line);
  display:flex;justify-content:space-between;align-items:center;gap:8px;
  background:rgba(12,15,20,0.45);
}
.mv-hd-title{display:inline-flex;align-items:center;gap:6px;font-size:14px;font-weight:650;color:var(--tx)}
.mv-clusters{
  display:flex;gap:6px;flex-wrap:wrap;padding:8px 12px;
  border-bottom:1px solid var(--line);background:rgba(14,20,28,0.55);
}
.mv-cl{
  display:inline-flex;align-items:center;gap:5px;font-size:13px;font-family:var(--mono);
  padding:4px 9px;border-radius:99px;background:var(--surface-2);border:1px solid var(--line);color:var(--tx-2);
}
.mv-stage{
  position:relative;height:360px;min-height:360px;max-height:360px;overflow:hidden;
  background:radial-gradient(circle at 50% 42%, #182722 0%, #11191d 72%, #0e131a 100%);
  contain:layout;
}
.mv-svg{position:absolute;inset:0;width:100%;height:100%;pointer-events:none;z-index:1}
.mv-arc{
  fill:none;stroke:var(--acc);stroke-width:1.6;stroke-dasharray:4 4;
  opacity:.72;animation:mv-flow 1.4s linear infinite;
}
.mv-arc.res{stroke:var(--ok);stroke-dasharray:2 5;stroke-width:2.1;animation:mv-flow 1.1s linear infinite}
@keyframes mv-flow{to{stroke-dashoffset:-16}}
.mv-foot{fill:var(--ok);opacity:0;animation:mv-step 1.8s ease-in-out infinite}
@keyframes mv-step{0%,100%{opacity:.15}50%{opacity:.95}}

.mv-node{
  position:absolute;transform:translate(-50%,-50%);z-index:2;
  width:146px;min-height:44px;padding:8px 8px 7px;border-radius:var(--r-md);
  background:rgba(19,24,32,0.88);border:1px solid var(--line);
  cursor:pointer;color:var(--tx);text-align:center;
  display:flex;flex-direction:column;align-items:center;gap:3px;
  transition:border-color .15s ease, background .15s ease, transform .15s ease;
}
.mv-node:hover{z-index:8;border-color:var(--line-strong);background:rgba(26,33,44,0.96);transform:translate(-50%,-52%)}
.mv-node.sel{z-index:6;border-color:var(--acc);background:rgba(94,160,255,0.16);box-shadow:0 0 0 2px rgba(94,160,255,0.2)}
.mv-node.hub{border-color:rgba(240,189,84,0.28)}
.mv-sprite-row{display:flex;align-items:flex-end;justify-content:center;gap:5px;height:30px;position:relative}
.mv-bldg-mini{
  width:22px;height:22px;border-radius:3px;background:#202937;
  border:1px solid rgba(255,255,255,0.12);position:relative;overflow:hidden;
}
.mv-bldg-mini i{
  display:block;height:8px;width:100%;background-size:12px 12px;image-rendering:pixelated;
}
.mv-bldg-mini.lit::after{
  content:'';position:absolute;bottom:2px;left:7px;width:6px;height:7px;border-radius:2px 2px 0 0;
  background:#f0bd54;box-shadow:0 0 6px rgba(240,189,84,0.6);
}
.mv-vimg{width:26px;height:26px;display:block}
.mv-node.st-working .mv-vimg{animation:v-work .65s ease-in-out infinite}
.mv-node.st-done .mv-vimg{opacity:.8}
.mv-bubble-tag{
  position:absolute;top:-16px;right:-10px;
  background:var(--acc);color:#061121;font-size:13px;font-weight:700;
  padding:2px 7px;border-radius:99px;line-height:1.2;white-space:nowrap;
  box-shadow:0 2px 6px rgba(0,0,0,0.4);
}
.mv-bubble-tag.res{background:var(--ok)}
.mv-name{display:inline-flex;align-items:center;gap:5px;font-size:14px;font-weight:650;line-height:1.25}
.mv-task{
  font-size:13px;color:var(--tx-2);line-height:1.32;max-width:100%;
  display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;
}
.mv-tip{
  display:none;position:absolute;bottom:calc(100% + 8px);left:50%;transform:translateX(-50%);
  width:260px;padding:10px 12px;border-radius:var(--r-sm);
  background:#0a0d12;border:1px solid var(--line-strong);
  box-shadow:0 8px 24px rgba(0,0,0,0.65);text-align:left;pointer-events:none;z-index:20;
  font-size:13.5px;line-height:1.45;
}
.mv-node:hover .mv-tip{display:block}
.mv-foot-card{
  padding:10px 14px;border-top:1px solid var(--line);background:rgba(12,15,20,0.5);
  font-size:14px;min-height:48px;max-height:76px;overflow-y:auto;
}
.mv-feed-box{
  background:var(--surface-1);border:1px solid var(--line);border-radius:var(--r-lg);
  box-shadow:var(--shadow);overflow:hidden;contain:layout;display:flex;flex-direction:column;
}
.mv-feed-hd{
  padding:8px 14px;border-bottom:1px solid var(--line);background:rgba(12,15,20,0.45);
  display:flex;justify-content:space-between;align-items:center;gap:8px;flex:0 0 auto;
}
.mv-feed-scroll{
  padding:10px 14px;max-height:min(220px, calc(100dvh - 640px));min-height:130px;
  overflow-y:auto;display:flex;flex-direction:column;gap:6px;
}
.mv-feed-line{font-size:13.5px;line-height:1.4;color:var(--tx-2);word-break:break-word}
.mv-feed-line b{font-weight:650}

/* Live Activity Feed Overlay (expanded from Chat side panel) */
.live-overlay{
  position:fixed;inset:0;z-index:40;background:var(--bg);
  display:flex;flex-direction:column;
}
.live-overlay-hd{
  flex:0 0 auto;background:rgba(12,15,20,0.94);backdrop-filter:blur(12px);
  border-bottom:1px solid var(--line);padding:12px 16px;
}
.live-overlay-hd-in{
  max-width:1120px;margin:0 auto;display:flex;justify-content:space-between;align-items:center;gap:12px;
}
.live-overlay-body{
  flex:1 1 auto;overflow-y:auto;padding:16px 16px 32px;
}
.live-overlay-in{max-width:1120px;margin:0 auto}
.live-list{
  background:var(--surface-1);border:1px solid var(--line);border-radius:var(--r-lg);
  box-shadow:var(--shadow);padding:8px 14px;display:flex;flex-direction:column;
}
.live-row{
  display:flex;align-items:baseline;gap:10px;padding:10px 0;
  border-top:1px solid rgba(255,255,255,0.05);font-size:15.5px;line-height:1.5;
}
.live-row:first-child{border-top:0}
.live-ts{font-family:var(--mono);font-size:13px;color:var(--tx-3);flex-shrink:0}
.live-body{min-width:0;flex:1;word-break:break-word}
.live-who{font-weight:650}
.live-cnt{
  display:inline-block;margin-left:6px;padding:1px 7px;border-radius:99px;
  background:var(--surface-3);color:var(--tx-2);font-family:var(--mono);font-size:13px;
}
.live-tag{
  display:inline-block;margin-left:6px;padding:1px 7px;border-radius:6px;
  background:var(--surface-2);border:1px solid var(--line);color:var(--tx-3);font-size:13px;
}

/* Village Scene */
.village-card{
  position:relative;overflow:hidden;border-radius:var(--r-lg);
  border:1px solid var(--line);box-shadow:var(--shadow);margin-bottom:16px;
  background:var(--surface-1);
}
.sky{
  position:relative;padding:16px 12px 0;min-height:176px;
  transition:background 1s ease;overflow:hidden;
}
.sky.night{background:linear-gradient(180deg,#090d18 0%,#121a2d 62%,#1a2436 100%)}
.sky.dawn{background:linear-gradient(180deg,#14192c 0%,#26273c 55%,#39313d 100%)}
.sky.day{background:linear-gradient(180deg,#122238 0%,#1c3552 62%,#25435e 100%)}
.sky.dusk{background:linear-gradient(180deg,#111728 0%,#232338 55%,#342a3a 100%)}

.sky-hud{
  display:flex;justify-content:space-between;align-items:center;
  position:relative;z-index:3;margin-bottom:8px;
}
.sky-badge{
  display:inline-flex;align-items:center;gap:6px;
  font-size:13px;color:var(--tx-2);background:rgba(12,15,20,0.55);
  border:1px solid rgba(255,255,255,0.1);border-radius:99px;padding:4px 12px;
  backdrop-filter:blur(6px);
}
.celestial{
  position:absolute;top:14px;right:18px;width:28px;height:28px;border-radius:50%;
  pointer-events:none;z-index:1;
}
.sky.night .celestial{background:#e7edf8;box-shadow:0 0 18px rgba(210,226,255,0.38)}
.sky.day .celestial{background:#f5c86b;box-shadow:0 0 24px rgba(245,200,107,0.42)}
.sky.dawn .celestial,.sky.dusk .celestial{background:#e89b6c;box-shadow:0 0 22px rgba(232,155,108,0.35)}
.stars{
  position:absolute;inset:0;pointer-events:none;z-index:1;opacity:.6;
  background-image:
    radial-gradient(1px 1px at 14% 22%,#fff,transparent),
    radial-gradient(1.5px 1.5px at 31% 14%,#cfe0ff,transparent),
    radial-gradient(1px 1px at 54% 26%,#fff,transparent),
    radial-gradient(1.5px 1.5px at 72% 18%,#cfe0ff,transparent),
    radial-gradient(1px 1px at 86% 32%,#fff,transparent),
    radial-gradient(1px 1px at 42% 36%,#fff,transparent);
}

/* Cluster Towers on the Hill */
.hill-row{
  position:relative;z-index:3;
  display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px;
  align-items:end;padding:12px 4px 10px;
}
.hill-bg{
  position:absolute;left:-6%;right:-6%;bottom:-24px;height:68px;
  background:linear-gradient(180deg,#162622 0%,#101c1a 100%);
  border-top:1px solid rgba(62,201,127,0.16);
  border-radius:50% 50% 0 0 / 34px 34px 0 0;z-index:2;
}
.tower-btn{
  background:none;border:0;padding:6px 4px;min-height:44px;cursor:pointer;color:var(--tx);
  display:flex;flex-direction:column;align-items:center;gap:5px;
  border-radius:var(--r-md);transition:transform .15s ease, background .15s ease;
}
.tower-btn:hover{background:rgba(255,255,255,0.05);transform:translateY(-2px)}
.tower-btn.sel{background:rgba(94,160,255,0.14);outline:1px solid var(--acc-border)}
.tower-body{
  position:relative;width:48px;height:62px;border-radius:6px 6px 2px 2px;
  background:linear-gradient(180deg,#252e3d 0%,#1a212d 100%);
  border:1px solid rgba(255,255,255,0.12);
  display:flex;flex-direction:column;align-items:center;justify-content:space-between;padding:6px 5px;
}
.tower-body::before{
  content:'';position:absolute;top:-7px;left:6px;right:6px;height:7px;
  background:repeating-linear-gradient(90deg,#2c3648 0 6px,transparent 6px 10px);
}
.tower-wins{display:grid;grid-template-columns:repeat(2,1fr);gap:4px;width:100%}
.twin{height:7px;border-radius:2px;background:#0e131b;border:1px solid rgba(255,255,255,0.06)}
.twin.lit{background:#f4c55b;box-shadow:0 0 8px rgba(244,197,91,0.55);border-color:#ffe39e}
.twin.err{background:rgba(224,99,92,0.45);border-color:rgba(224,99,92,0.7)}
.tower-rings{display:flex;gap:3px;min-height:14px;align-items:center;justify-content:center}
.tower-lbl{font-size:13px;font-family:var(--mono);color:var(--tx-2);max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}

/* Village Grounds (Buildings & Villagers) */
.grounds{
  position:relative;padding:16px 12px 14px;
  background:linear-gradient(180deg,#121c19 0%,#11161d 100%);
  border-top:1px solid rgba(255,255,255,0.06);
}
.village-grid{
  display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:10px;
}
.plot{
  position:relative;display:flex;flex-direction:column;align-items:center;gap:6px;
  min-height:44px;padding:14px 10px 12px;border-radius:var(--r-md);
  background:rgba(19,24,32,0.78);border:1px solid var(--line);
  cursor:pointer;color:var(--tx);text-align:center;
  transition:transform .15s ease, border-color .15s ease, background .15s ease;
}
.plot:hover{border-color:var(--line-strong);transform:translateY(-2px)}
.plot.sel{border-color:var(--acc-border);background:rgba(94,160,255,0.10)}
.plot-stage{
  position:relative;width:132px;height:74px;
  display:flex;align-items:flex-end;justify-content:center;gap:8px;
}
.bldg{
  position:relative;width:80px;height:56px;border-radius:4px;
  background:#1f2734;border:1px solid rgba(255,255,255,0.11);
  display:flex;flex-direction:column;align-items:center;justify-content:flex-end;padding-bottom:4px;
  overflow:visible;
}
.bldg-roof{
  position:absolute;top:-12px;left:-4px;right:-4px;height:18px;
  border-radius:4px 4px 2px 2px;overflow:hidden;
  background-size:16px 16px;image-rendering:pixelated;
  border:1px solid rgba(0,0,0,0.45);
}
.bldg-door{width:14px;height:18px;border-radius:3px 3px 0 0;background:#0e1218;border:1px solid rgba(255,255,255,0.08)}
.bldg.active .bldg-door{background:#f0bd54;box-shadow:0 0 10px rgba(240,189,84,0.45)}
.bldg-sign{
  font-size:13px;letter-spacing:.01em;
  color:var(--tx-2);margin-bottom:4px;font-weight:600;line-height:1.1;
}
.tree-px{width:20px;height:20px;position:absolute;left:-4px;bottom:0;opacity:.85}

/* Villager Sprite + State Animations */
.villager-wrap{
  position:relative;width:38px;height:42px;
  display:flex;align-items:flex-end;justify-content:center;
}
.villager-img{width:34px;height:34px;display:block;filter:drop-shadow(0 2px 2px rgba(0,0,0,0.5))}
.state-fx{
  position:absolute;top:-8px;right:-6px;font-size:13px;line-height:1;
  pointer-events:none;
}
.villager-wrap.st-working .villager-img{animation:v-work .65s ease-in-out infinite}
.villager-wrap.st-working .state-fx{animation:v-spark 1s ease-in-out infinite}
.villager-wrap.st-waiting .villager-img{transform:translateY(3px) scaleY(0.92);opacity:.92}
.villager-wrap.st-done .villager-img{transform:translateY(4px) scaleY(0.88);opacity:.78}
.villager-wrap.st-done .state-fx{color:var(--acc);font-family:var(--mono);font-size:13px;animation:v-zzz 2.4s ease-in-out infinite}
.villager-wrap.st-error .state-fx{color:var(--bad);animation:v-cloud 2s ease-in-out infinite}

@keyframes v-work{0%,100%{transform:translateY(0) rotate(0deg)}50%{transform:translateY(-4px) rotate(-5deg)}}
@keyframes v-spark{0%,100%{opacity:.4;transform:scale(.85)}50%{opacity:1;transform:scale(1.15)}}
@keyframes v-zzz{0%{opacity:0;transform:translateY(4px)}50%{opacity:.9;transform:translateY(-3px)}100%{opacity:0;transform:translateY(-8px)}}
@keyframes v-cloud{0%,100%{transform:translateX(-1px)}50%{transform:translateX(2px)}}

.plot-name{display:inline-flex;align-items:center;gap:6px;font-size:15px;font-weight:650}
.plot-role{font-size:13px;color:var(--tx-2)}

/* KPI Strip & Cards */
.kpis{display:grid;grid-template-columns:repeat(2,1fr);gap:8px;margin-bottom:16px}
.kpi{
  background:var(--surface-1);border:1px solid var(--line);border-radius:var(--r-md);
  padding:14px;box-shadow:var(--shadow);display:flex;flex-direction:column;gap:4px;
}
.kpi-val{font-size:22px;font-weight:650;font-family:var(--mono);font-variant-numeric:tabular-nums;line-height:1.2}
.kpi-lbl{font-size:13px;color:var(--tx-3);text-transform:uppercase;letter-spacing:.04em}

.grid{display:grid;grid-template-columns:1fr;gap:12px}
.card{
  background:var(--surface-1);border:1px solid var(--line);border-radius:var(--r-lg);
  padding:16px;box-shadow:var(--shadow);margin-bottom:12px;
}
.grid .card{margin-bottom:0}
.card-hd{display:flex;align-items:center;justify-content:space-between;gap:8px;margin:0 0 12px}
.card-title{display:inline-flex;align-items:center;gap:8px;font-size:16px;font-weight:650;color:var(--tx)}
.sec-lbl{font-size:13px;font-weight:600;text-transform:uppercase;letter-spacing:.05em;color:var(--tx-3);margin:14px 0 6px}
.card h2{
  font-size:13.5px;font-weight:650;text-transform:uppercase;letter-spacing:.05em;
  color:var(--tx-2);margin:0 0 12px;display:flex;align-items:center;justify-content:space-between;gap:8px;
}

/* Jobs & Runs */
.slurm-row{display:flex;justify-content:space-between;align-items:center;gap:8px;min-height:40px;padding:8px 0;border-top:1px solid var(--line);font-size:14px}
.slurm-row:first-of-type{border-top:0;padding-top:0}
.slurm-name{display:inline-flex;align-items:center;gap:8px;font-weight:500;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.run-card{background:var(--surface-2);border:1px solid var(--line);border-radius:var(--r-md);padding:14px;margin-top:10px}
.run-card.stalled,.run-card.failed{border-left:3px solid var(--bad)}
.run-top{display:flex;justify-content:space-between;align-items:baseline;gap:8px;margin-bottom:8px}
.run-id{font-family:var(--mono);font-size:14.5px;font-weight:600;color:var(--tx);word-break:break-all}
.run-pct{font-family:var(--mono);font-size:14px;font-weight:600;color:var(--acc);flex-shrink:0}
.bar{position:relative;height:8px;background:var(--surface-3);border-radius:99px;overflow:visible;margin:8px 0 10px}
.bar i{display:block;height:100%;background:var(--acc);border-radius:99px;transition:width .35s ease}
.bar.over i{background:var(--warn)}
.bar-cap{
  position:absolute;top:-5px;bottom:-5px;width:2px;background:var(--tx-2);
  border-radius:2px;pointer-events:none;
}
.bar-cap-lbl{
  position:absolute;top:-22px;transform:translateX(-50%);
  font-size:13px;font-family:var(--mono);color:var(--tx-2);white-space:nowrap;
}
.bar.indet{overflow:hidden}
.bar.indet i{width:35%;opacity:.55;animation:indet 1.6s ease-in-out infinite}
@keyframes indet{0%{transform:translateX(-100%)}100%{transform:translateX(300%)}}
.run-meta{display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;font-size:13.5px;color:var(--tx-2);font-family:var(--mono)}
.eta-badge{display:inline-flex;align-items:center;gap:4px;padding:3px 9px;border-radius:6px;background:var(--acc-soft);color:var(--acc);font-size:13px;font-weight:600}
.done-row{display:flex;justify-content:space-between;align-items:center;gap:8px;min-height:36px;padding:6px 0;font-size:14px;border-top:1px solid rgba(255,255,255,0.04)}
.done-row:first-of-type{border-top:0}
.done-id{display:inline-flex;align-items:center;gap:6px;font-family:var(--mono);color:var(--tx-2);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.empty-note{font-size:14px;color:var(--tx-3);padding:6px 0}

/* DaisyUI-inspired Chat Pattern (MIT) */
.chips{display:flex;gap:8px;margin-bottom:14px;flex-wrap:wrap;align-items:center}
.chip{
  display:inline-flex;align-items:center;gap:6px;min-height:40px;
  padding:8px 14px;border-radius:99px;border:1px solid var(--line);
  background:var(--surface-1);font-size:14px;color:var(--tx-2);
  cursor:pointer;user-select:none;transition:all .15s ease;
}
.chip:hover{border-color:var(--line-strong);color:var(--tx)}
.chip.on{color:var(--acc);border-color:var(--acc-border);background:var(--acc-soft);font-weight:600}

#feed{display:flex;flex-direction:column;gap:12px;padding-bottom:8px}
.chat{display:grid;column-gap:8px;padding:2px 0}
.chat-start{place-items:start}
.chat-end{place-items:end}
.chat-header{display:flex;align-items:center;gap:8px;font-size:14px;margin-bottom:5px;padding:0 4px}
.chat-header .who{font-weight:650}
.chat-header time{font-family:var(--mono);font-size:13px;color:var(--tx-3)}
.chat-bubble{
  position:relative;display:block;max-width:min(100%, 92%);
  padding:12px 16px;border-radius:var(--r-lg);
  background:var(--surface-1);border:1px solid var(--line);
  box-shadow:var(--shadow);word-wrap:anywhere;font-size:16px;line-height:1.58;
}
.chat-start .chat-bubble{border-bottom-left-radius:4px}
.chat-end .chat-bubble{
  border-bottom-right-radius:4px;
  background:rgba(94,160,255,0.11);border-color:var(--acc-border);
}
.chat-bubble.status{background:transparent;border-style:dashed;box-shadow:none;padding:8px 14px;opacity:.8;font-size:14px}
.chat-bubble.result{font-family:var(--mono);font-size:13.5px;background:var(--surface-2);opacity:.94}

/* Slim one-line notes for automated "runs" notifications in Chat */
.run-note{
  display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;
  padding:7px 12px;border-radius:var(--r-sm);
  background:rgba(255,255,255,0.03);border:1px solid var(--line);
  color:var(--tx-2);font-size:14px;line-height:1.4;
}
.run-note.batch{
  background:var(--acc-soft);border-color:var(--acc-border);color:var(--tx);
  padding:9px 14px;
}
.run-note-tx{flex:1;min-width:180px;word-break:break-word}

/* Compact Per-Agent Live Activity Strip inside Chat (round 13) */
.ag-strip{
  background:var(--surface-1);border:1px solid var(--line);border-radius:var(--r-md);
  margin-bottom:12px;overflow:hidden;
}
.ag-row{border-top:1px solid var(--line)}
.ag-row:first-child{border-top:0}
.ag-row-btn{
  width:100%;min-height:44px;padding:8px 12px;border:0;border-radius:0;
  background:transparent;color:var(--tx);cursor:pointer;text-align:left;
  display:flex;align-items:center;gap:8px;font-size:14px;line-height:1.4;
}
.ag-row-btn:hover{background:rgba(255,255,255,0.03)}
.ag-row-name{font-weight:650;flex-shrink:0}
.ag-row-mid{
  flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;
  color:var(--tx-2);
}
.ag-row-act{color:var(--tx);font-family:var(--mono);font-size:13px}
.ag-prog{
  flex-shrink:0;padding:1px 7px;border-radius:99px;
  background:var(--acc-soft);color:var(--acc);font-family:var(--mono);font-size:13px;font-weight:600;
}
.ag-stale{
  flex-shrink:0;padding:1px 7px;border-radius:99px;
  background:rgba(227,173,66,0.14);border:1px solid rgba(227,173,66,0.35);
  color:#f3c474;font-size:13px;font-weight:600;
}
.ag-row-meta{flex-shrink:0;font-family:var(--mono);font-size:13px;color:var(--tx-3)}
.ag-exp{
  padding:6px 12px 10px 26px;background:rgba(9,12,17,0.5);
  border-top:1px solid rgba(255,255,255,0.05);
  display:flex;flex-direction:column;gap:4px;
}
.ag-exp-ev{font-size:13px;line-height:1.4;color:var(--tx-2);word-break:break-word}

/* Toast notifications for finished runs (top on phones, bottom-right on desktop, max 3) */
.toast-stack{
  position:fixed;top:12px;left:12px;right:12px;z-index:45;
  display:flex;flex-direction:column;gap:8px;pointer-events:none;
}
.toast{
  pointer-events:auto;padding:12px 14px;border-radius:var(--r-md);
  background:rgba(19,24,32,0.97);border:1px solid var(--line-strong);
  box-shadow:0 10px 28px rgba(0,0,0,0.55);backdrop-filter:blur(12px);
  color:var(--tx);font-size:14.5px;line-height:1.45;
  display:flex;flex-direction:column;gap:8px;
}
.toast.batch{border-color:var(--acc-border);background:rgba(20,30,46,0.98)}
.toast-top{display:flex;align-items:flex-start;justify-content:space-between;gap:10px}
.toast-acts{display:flex;align-items:center;gap:8px;justify-content:flex-end}
.btn-acc{
  background:var(--acc);color:#061121;border:0;font-weight:650;font-size:14px;
  min-height:40px;padding:8px 14px;border-radius:var(--r-sm);cursor:pointer;
  display:inline-flex;align-items:center;gap:6px;
}
.btn-acc:hover{opacity:.92}
.btn-acc:disabled{opacity:.45;cursor:not-allowed}

/* Markdown rendered by Marked + DOMPurify */
.md p{margin:.4em 0}.md p:first-child{margin-top:0}.md p:last-child{margin-bottom:0}
.md h1,.md h2,.md h3,.md h4{margin:.75em 0 .35em;font-size:1.05em;font-weight:650}
.md ul,.md ol{margin:.4em 0;padding-left:1.4em}.md li{margin:.25em 0}
.md code{background:rgba(0,0,0,0.32);border:1px solid var(--line);border-radius:5px;padding:1px 5px;font-size:.88em;font-family:var(--mono)}
.md pre{margin:.55em 0;max-height:none}.md pre code{border:0;padding:0;background:none}
.md a{color:var(--acc);text-decoration:none}.md a:hover{text-decoration:underline}
.md hr{border:0;border-top:1px solid var(--line);margin:.8em 0}
.md table{border-collapse:collapse;font-size:14px;width:100%;display:block;overflow-x:auto;margin:.55em 0;border:1px solid var(--line);border-radius:var(--r-sm)}
.md th,.md td{padding:7px 11px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
.md th{background:var(--surface-2);white-space:nowrap;font-weight:600}
.md tr:last-child td{border-bottom:0}

.clip{max-height:12em;overflow:hidden;position:relative;-webkit-mask-image:linear-gradient(#000 68%,transparent);mask-image:linear-gradient(#000 68%,transparent)}
.more{display:inline-flex;align-items:center;gap:4px;min-height:40px;margin-top:6px;color:var(--acc);font-size:14px;font-weight:600;background:none;border:0;padding:8px 4px;cursor:pointer}
.more:hover{text-decoration:underline}

/* Worklog */
.wl{border:1px solid var(--line);border-radius:var(--r-md);background:var(--surface-1);overflow:hidden}
.wl>.hd{min-height:44px;padding:10px 14px;cursor:pointer;display:flex;justify-content:space-between;align-items:center;gap:8px;font-size:14.5px}
.wl>.hd:hover{background:rgba(255,255,255,0.02)}
.wl .hd-l{display:flex;align-items:center;gap:8px;min-width:0}
.wl .st{border-top:1px solid var(--line);padding:8px 14px;background:rgba(0,0,0,0.14)}
.wl .st .sh{min-height:42px;display:flex;gap:8px;align-items:center;cursor:pointer;font-size:14px}
.wl .st .sh span.c{flex:1;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-family:var(--mono);font-size:13.5px}
.wl pre{margin:6px 0 0;padding:10px;font-size:13px;max-height:14em;overflow:auto;white-space:pre-wrap;word-break:break-all}
.wl .lbl{color:var(--tx-3);font-size:13px;text-transform:uppercase;letter-spacing:.04em;margin-top:8px}

.typing{display:inline-flex;gap:5px;padding:4px 2px}
.typing i{width:7px;height:7px;border-radius:50%;background:var(--acc);animation:bl 1.2s infinite}
.typing i:nth-child(2){animation-delay:.2s}.typing i:nth-child(3){animation-delay:.4s}
@keyframes bl{0%,60%,100%{opacity:.22}30%{opacity:1}}

.new-msgs-wrap{
  position:fixed;left:0;right:0;bottom:calc(134px + env(safe-area-inset-bottom));z-index:23;
  display:flex;justify-content:center;pointer-events:none;padding:0 16px;
}
.new-msgs-pill{
  pointer-events:auto;display:inline-flex;align-items:center;gap:6px;min-height:40px;
  padding:8px 16px;border-radius:99px;border:1px solid var(--acc-border);
  background:rgba(19,24,32,0.96);color:var(--acc);
  font-size:14px;font-weight:600;cursor:pointer;
  box-shadow:0 6px 20px rgba(0,0,0,0.45);
  backdrop-filter:blur(10px);
}
.new-msgs-pill:hover{background:var(--surface-2)}

/* Compose Bar (always fixed above bottom nav / keyboard on phones & desktop) */
.compose-outer{
  position:fixed;left:0;right:0;width:100%;max-width:100vw;box-sizing:border-box;
  bottom:calc(max(var(--kb, 0px), env(keyboard-inset-height, 0px)) + 62px + env(safe-area-inset-bottom));
  z-index:24;padding:8px max(8px, env(safe-area-inset-right)) 8px max(8px, env(safe-area-inset-left));
  background:rgba(12,15,20,0.96);
  backdrop-filter:blur(12px);-webkit-backdrop-filter:blur(12px);
  border-top:1px solid var(--line);
}
body.kb-open .compose-outer{
  bottom:max(var(--kb, 0px), env(keyboard-inset-height, 0px));
}
.compose-slot{max-width:1360px;margin:0 auto;width:100%;min-width:0}
.compose{position:relative;width:100%;max-width:100%;min-width:0;min-height:54px;margin:0;display:flex;gap:6px;align-items:center}
select,textarea,button{font:inherit;color:var(--tx);border-radius:var(--r-md)}
select#to{display:none;flex:0 0 auto;background:var(--surface-2);border:1px solid var(--line);padding:0 12px;height:48px;font-size:14px;min-width:128px;max-width:176px;cursor:pointer}
.to-mob-btn{
  flex:0 0 auto;display:inline-flex;align-items:center;gap:4px;
  height:40px;max-height:40px;max-width:96px;padding:0 9px;
  background:var(--surface-2);border:1px solid var(--line);border-radius:var(--r-md);
  color:var(--acc);font-size:13.5px;font-weight:600;cursor:pointer;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis;
}
.to-mob-btn:hover,.to-mob-btn.on{border-color:var(--acc-border);background:var(--acc-soft)}
.to-pop{
  position:absolute;left:0;bottom:calc(100% + 8px);z-index:30;
  min-width:190px;max-width:calc(100vw - 24px);padding:6px;
  background:rgba(19,24,32,0.98);border:1px solid var(--line-strong);
  border-radius:var(--r-md);box-shadow:0 10px 28px rgba(0,0,0,0.6);
  display:flex;flex-direction:column;gap:4px;
}
.to-opt{
  display:flex;align-items:center;justify-content:space-between;gap:8px;
  min-height:42px;padding:8px 12px;border:0;border-radius:var(--r-sm);
  background:transparent;color:var(--tx);font-size:14px;text-align:left;cursor:pointer;
}
.to-opt:hover{background:var(--surface-2)}
.to-opt.on{background:var(--acc-soft);color:var(--acc);font-weight:600}
select:focus,textarea:focus{outline:none;border-color:var(--acc-border)}
textarea{flex:1 1 0%;width:0;min-width:0;background:var(--surface-2);border:1px solid var(--line);padding:10px 12px;height:44px;min-height:44px;resize:none;line-height:1.4;font-size:16px}
textarea::placeholder{color:var(--tx-3)}
button.send{
  flex:0 0 auto;background:var(--acc);color:#061121;border:0;font-weight:650;font-size:14.5px;
  height:44px;min-height:44px;min-width:48px;padding:0 12px;cursor:pointer;
  display:inline-flex;align-items:center;justify-content:center;gap:6px;
}
button.send .send-lbl{display:none}
button.send:disabled{opacity:.45;cursor:not-allowed}

/* Agents, Terminals, Quota, uPlot */
.agent-card{display:flex;flex-direction:column;gap:8px}
.agent-role{font-size:14px;color:var(--acc);font-weight:500}
.agent-task{font-size:14px;color:var(--tx-2);line-height:1.5;word-break:break-word}
.term-row{
  display:flex;justify-content:space-between;align-items:center;gap:8px;
  min-height:48px;padding:12px 10px;margin:0 -10px;border-radius:var(--r-sm);
  border-top:1px solid var(--line);cursor:pointer;transition:background .15s ease;
}
.term-row:first-of-type{border-top:0}
.term-row:hover{background:var(--surface-2)}
.term-addr{font-family:var(--mono);font-size:13.5px;color:var(--acc);background:var(--acc-soft);padding:3px 8px;border-radius:6px}
.btn-ghost{background:var(--surface-2);border:1px solid var(--line);color:var(--tx-2);font-size:13.5px;min-height:40px;padding:8px 14px;border-radius:var(--r-sm);cursor:pointer;display:inline-flex;align-items:center}
.btn-ghost:hover{color:var(--tx);border-color:var(--line-strong)}
pre{background:#090c10;border:1px solid var(--line);border-radius:var(--r-md);padding:12px;font-family:var(--mono);font-size:13px;line-height:1.5;overflow:auto;max-height:52vh;white-space:pre-wrap;margin:0;color:#cfd8e6}

.quota-item{padding:18px 0 10px;border-top:1px solid var(--line)}
.quota-item:first-of-type{border-top:0}
.sock-list{display:flex;flex-wrap:wrap;gap:8px}
.sock-pill{display:inline-flex;align-items:center;gap:6px;min-height:40px;padding:8px 14px;border-radius:var(--r-sm);background:var(--surface-2);border:1px solid var(--line);font-family:var(--mono);font-size:14px}
.uplot-wrap{width:100%;overflow:hidden;margin-top:8px}
.u-legend{font-size:13px !important;color:var(--tx-2) !important;font-family:var(--mono) !important}

/* Bottom Navigation (5 crisp tabs, >=50px tap targets) */
nav{
  position:fixed;bottom:0;left:0;right:0;z-index:25;
  display:grid;grid-template-columns:repeat(5,1fr);
  background:rgba(15,19,26,0.95);
  backdrop-filter:blur(14px);-webkit-backdrop-filter:blur(14px);
  border-top:1px solid var(--line);
  padding:4px 4px calc(6px + env(safe-area-inset-bottom));
}
nav button{
  background:none;border:0;border-radius:var(--r-md);min-height:50px;
  padding:6px 2px;color:var(--tx-3);font-size:13px;font-weight:500;
  display:flex;flex-direction:column;align-items:center;justify-content:center;gap:3px;
  cursor:pointer;transition:color .15s ease, background .15s ease;white-space:nowrap;
}
nav button svg{width:19px;height:19px}
nav button:hover{color:var(--tx-2)}
nav button.on{color:var(--acc);font-weight:600}

@media (min-width:768px){
  body{padding-bottom:104px}
  body.has-compose{padding-bottom:184px}
  .hdr-in{padding:12px 24px 0}
  .sbar{padding:10px 24px}
  .sbar-runs{grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:12px}
  main{padding:20px 24px 0}
  .grid{grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}
  .kpis{grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:20px}
  .chat-bubble{max-width:min(100%, 88%)}
  .toast-stack{top:auto;left:auto;bottom:84px;right:20px;width:400px;max-width:calc(100vw - 40px)}
  .new-msgs-wrap{bottom:150px}
  .compose-outer{
    bottom:78px;background:transparent;border-top:0;backdrop-filter:none;
    padding:0 24px;pointer-events:none;
  }
  .compose{
    pointer-events:auto;gap:10px;min-height:58px;
    background:rgba(19,24,32,0.96);border:1px solid var(--line-strong);
    border-radius:var(--r-lg);padding:8px;box-shadow:0 8px 28px rgba(0,0,0,0.45);
    backdrop-filter:blur(14px);
  }
  select#to{display:block}
  .to-mob-btn,.to-pop{display:none}
  textarea{height:48px;min-height:48px;padding:12px 14px}
  button.send{height:48px;min-height:48px;min-width:88px;padding:0 20px;font-size:15px}
  button.send .send-lbl{display:inline}
  nav{
    display:grid;grid-template-columns:repeat(5,1fr);overflow:visible;
    left:50%;right:auto;bottom:14px;transform:translateX(-50%);
    width:min(680px, calc(100% - 32px));
    border:1px solid var(--line-strong);border-radius:var(--r-lg);
    padding:4px 6px;box-shadow:0 8px 28px rgba(0,0,0,0.45);
  }
  nav button{flex-direction:row;gap:7px;min-height:44px;padding:10px 10px;font-size:14px}
  nav button.on{background:var(--acc-soft)}
}

@media (min-width:1024px){
  body.has-compose{padding-bottom:184px}
  .chat-layout{
    display:grid;
    grid-template-columns:minmax(0, 1fr) 420px;
    gap:20px;
    align-items:start;
  }
  body.chat-split .compose-slot{
    display:grid;
    grid-template-columns:minmax(0, 1fr) 420px;
    gap:20px;
    align-items:stretch;
    justify-items:stretch;
  }
  body.chat-split .compose{
    grid-column:1;
    width:100%;
  }
  body.chat-split .new-msgs-wrap{
    padding-right:464px;
  }
  .mini-village-aside{
    display:block;
    position:sticky;
    top:144px;
    margin-bottom:0;
    contain:layout;
  }
  #mv-mobile-slot{display:none !important}
  .mob-v-toggle{display:none}
}

@media (prefers-reduced-motion:reduce){
  *,*::before,*::after{animation:none !important;transition:none !important}
}

/* ---- light theme (pastel) ---- */
html[data-theme="light"]{
  --bg:#f6f4fb; --surface-1:#ffffff; --surface-2:#f0edf8; --surface-3:#e6e2f2;
  --line:rgba(40,30,80,0.10); --line-strong:rgba(40,30,80,0.18);
  --tx:#2a2740; --tx-2:#5d5a78; --tx-3:#8a87a3;
  --acc:#6b8fe8; --acc-soft:rgba(140,170,240,0.22); --acc-border:rgba(107,143,232,0.45);
  --ok:#4fae84; --warn:#d49a3a; --bad:#d9707a; --done:#5fb5a0;
  --shadow:0 2px 8px rgba(60,50,110,0.10), inset 0 1px 0 rgba(255,255,255,0.6);
  color-scheme:light;
}
html[data-theme="light"] .btn-acc,html[data-theme="light"] button.send{background:#cfdcff;color:#2a3a6b;border:1px solid #b5c8f7}
html[data-theme="light"] .btn-ghost{background:#efe9fb;color:#4a4670;border:1px solid #ddd3f3}
html[data-theme="light"] button:not(.btn-acc):not(.btn-ghost):not(.send):not(#theme-tg){background-color:#e9f3ee;color:#2f4a3f}
html[data-theme="light"] select,html[data-theme="light"] textarea,html[data-theme="light"] input{background:#fff;color:var(--tx);border:1px solid var(--line-strong)}
html[data-theme="light"] [style*="rgba(255,255,255"],html[data-theme="light"] .card{border-color:var(--line)}
/* ---- light overrides (free-model generated, lead-checked) ---- */
html[data-theme="light"] header{background:rgba(255,255,255,0.9)}
html[data-theme="light"] .bell-badge{color:#2a2740}
html[data-theme="light"] .bell-panel{background:rgba(255,255,255,0.98);box-shadow:0 14px 36px rgba(88,72,140,0.18)}
html[data-theme="light"] .bell-hd{background:rgba(246,244,251,0.72)}
html[data-theme="light"] .warn-pill{color:#8a5a12;background:rgba(243,196,116,0.28);border-color:rgba(227,173,66,0.45)}
html[data-theme="light"] .warn-pill.err{color:#b23a34;background:rgba(224,99,92,0.14);border-color:rgba(224,99,92,0.35)}
html[data-theme="light"] .sbar-wrap{background:rgba(255,255,255,0.72)}
html[data-theme="light"] .mv-hd{background:rgba(246,244,251,0.72)}
html[data-theme="light"] .mv-clusters{background:rgba(238,232,250,0.72)}
html[data-theme="light"] .mv-stage{background:radial-gradient(circle at 50% 42%,#e4f3ea 0%,#eef1fb 72%,#f6f4fb 100%)}
html[data-theme="light"] .mv-node{background:rgba(255,255,255,0.92)}
html[data-theme="light"] .mv-node:hover{background:rgba(255,255,255,0.98)}
html[data-theme="light"] .mv-node.sel{background:rgba(94,160,255,0.22);box-shadow:0 0 0 2px rgba(94,160,255,0.3)}
html[data-theme="light"] .mv-bldg-mini{background:#dfe4f2;border-color:rgba(42,39,64,0.12)}
html[data-theme="light"] .mv-bubble-tag{color:#2a2740;box-shadow:0 2px 6px rgba(88,72,140,0.2)}
html[data-theme="light"] .mv-tip{background:#fffdfb;box-shadow:0 8px 24px rgba(88,72,140,0.22)}
html[data-theme="light"] .mv-foot-card{background:rgba(246,244,251,0.72)}
html[data-theme="light"] .mv-feed-hd{background:rgba(246,244,251,0.72)}
html[data-theme="light"] .live-overlay-hd{background:rgba(255,255,255,0.94)}
html[data-theme="light"] .live-row{border-top-color:rgba(42,39,64,0.08)}
html[data-theme="light"] .sky.night{background:linear-gradient(180deg,#e9e5f8 0%,#dfe8fb 62%,#d5e0f4 100%)}
html[data-theme="light"] .sky.dawn{background:linear-gradient(180deg,#ffe9ef 0%,#fde6dd 55%,#f8dcd4 100%)}
html[data-theme="light"] .sky.day{background:linear-gradient(180deg,#e3f2ff 0%,#d8ebff 62%,#cfe3fb 100%)}
html[data-theme="light"] .sky.dusk{background:linear-gradient(180deg,#f4e6f3 0%,#efe1f0 55%,#e7d8ec 100%)}
html[data-theme="light"] .sky-badge{background:rgba(255,255,255,0.72);border-color:rgba(42,39,64,0.1)}
html[data-theme="light"] .hill-bg{background:linear-gradient(180deg,#d9efdf 0%,#c9e5d3 100%)}
html[data-theme="light"] .tower-btn:hover{background:rgba(42,39,64,0.05)}
html[data-theme="light"] .tower-btn.sel{background:rgba(94,160,255,0.22)}
html[data-theme="light"] .tower-body{background:linear-gradient(180deg,#dce3f1 0%,#cdd6e8 100%);border-color:rgba(42,39,64,0.12)}
html[data-theme="light"] .tower-body::before{background:repeating-linear-gradient(90deg,#b7c4da 0 6px,transparent 6px 10px)}
html[data-theme="light"] .twin{background:#eef1f8;border-color:rgba(42,39,64,0.1)}
html[data-theme="light"] .grounds{background:linear-gradient(180deg,#e2f0e8 0%,#eceaf6 100%);border-top-color:rgba(42,39,64,0.08)}
html[data-theme="light"] .plot{background:rgba(255,255,255,0.85)}
html[data-theme="light"] .plot.sel{background:rgba(94,160,255,0.2)}
html[data-theme="light"] .bldg{background:#dfe4f0;border-color:rgba(42,39,64,0.12)}
html[data-theme="light"] .bldg-roof{border-color:rgba(42,39,64,0.18)}
html[data-theme="light"] .bldg-door{background:#b9c2d8;border-color:rgba(42,39,64,0.1)}
html[data-theme="light"] .villager-img{filter:drop-shadow(0 2px 2px rgba(72,64,110,0.2))}
html[data-theme="light"] .done-row{border-top-color:rgba(42,39,64,0.07)}
html[data-theme="light"] .chat-end .chat-bubble{background:rgba(94,160,255,0.18)}
html[data-theme="light"] .run-note{background:rgba(42,39,64,0.03)}
html[data-theme="light"] .ag-row-btn:hover{background:rgba(42,39,64,0.04)}
html[data-theme="light"] .ag-stale{background:rgba(243,196,116,0.3);border-color:rgba(227,173,66,0.45);color:#8a5a12}
html[data-theme="light"] .ag-exp{background:rgba(238,234,248,0.6);border-top-color:rgba(42,39,64,0.08)}
html[data-theme="light"] .toast{background:rgba(255,255,255,0.98);box-shadow:0 10px 28px rgba(88,72,140,0.2)}
html[data-theme="light"] .toast.batch{background:rgba(232,240,255,0.98)}
html[data-theme="light"] .btn-acc{color:#2a2740}
html[data-theme="light"] .md code{background:rgba(42,39,64,0.07)}
html[data-theme="light"] .wl>.hd:hover{background:rgba(42,39,64,0.03)}
html[data-theme="light"] .wl .st{background:rgba(42,39,64,0.04)}
html[data-theme="light"] .new-msgs-pill{background:rgba(255,255,255,0.98);box-shadow:0 6px 20px rgba(88,72,140,0.2)}
html[data-theme="light"] .compose-outer{background:rgba(255,255,255,0.96)}
html[data-theme="light"] .to-pop{background:rgba(255,255,255,0.98);box-shadow:0 10px 28px rgba(88,72,140,0.22)}
html[data-theme="light"] button.send{color:#2a2740}
html[data-theme="light"] pre{background:#f3f1fa;color:#2a2740}
html[data-theme="light"] nav{background:rgba(255,255,255,0.95)}

.proj-btn{display:flex;align-items:center;gap:8px;background:none;border:0;color:var(--tx);padding:0;cursor:pointer}
.proj-btn h1{margin:0}.proj-name{font-size:13px;font-weight:600;color:var(--acc);background:var(--acc-soft);border:1px solid var(--acc-border);padding:2px 9px;border-radius:99px}
.proj-caret{color:var(--tx-3);font-size:12px}
.proj-scrim{position:fixed;inset:0;z-index:80;background:rgba(0,0,0,0.4)}
.proj-drawer{position:absolute;top:0;left:0;bottom:0;width:min(300px,86vw);background:var(--surface-1);border-right:1px solid var(--line-strong);padding:calc(14px + env(safe-area-inset-top)) 12px;display:flex;flex-direction:column;gap:8px;overflow:auto}
.proj-hd{font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:var(--tx-3);padding:4px 6px}
.proj-item{display:flex;flex-direction:column;align-items:flex-start;gap:2px;text-align:left;background:var(--surface-2);border:1px solid var(--line);border-radius:var(--r-md);padding:10px 12px;color:var(--tx);cursor:pointer;min-height:48px}
.proj-item span{font-size:12.5px;color:var(--tx-3)}
.proj-add{background:var(--acc-soft);border:1px dashed var(--acc-border);color:var(--acc);border-radius:var(--r-md);padding:12px;font-weight:600;cursor:pointer;min-height:48px}
.proj-item.on{border-color:var(--acc-border);background:var(--acc-soft)}
#theme-tg{position:fixed;top:calc(8px + env(safe-area-inset-top));right:10px;z-index:60;width:38px;height:38px;border-radius:19px;border:1px solid var(--line-strong);background:var(--surface-2);color:var(--tx);font-size:18px;line-height:1;padding:0;cursor:pointer;opacity:.9}
</style>
<script>
(function(){var k="theme",t=localStorage.getItem(k)||"dark";function ap(t){document.documentElement.setAttribute("data-theme",t);var m=document.querySelector('meta[name=theme-color]');if(m)m.content=t==="light"?"#f6f4fb":"#0c0f14";var b=document.getElementById("theme-tg");if(b)b.textContent=t==="light"?"\u263E":"\u2600";}
ap(t);window.addEventListener("DOMContentLoaded",function(){var b=document.createElement("button");b.id="theme-tg";b.title="Light / dark";b.onclick=function(){t=t==="light"?"dark":"light";localStorage.setItem(k,t);ap(t)};document.body.appendChild(b);ap(t)});})();
</script>
</head>
<body>
<div id="app"></div>

<script src="/static/marked.min.js"></script>
<script src="/static/purify.min.js"></script>
<script src="/static/uPlot.iife.min.js"></script>
<script src="/static/lucide.min.js"></script>
<script type="module">
import { html, render, useState, useEffect, useLayoutEffect, useRef } from '/static/htm-preact-standalone.mjs';

if (window.marked) {
  window.marked.setOptions({ gfm: true, breaks: true });
}

/* ---------- Utilities ---------- */
const ago = t => {
  if (!t) return '?';
  const s = Math.max(0, Date.now() / 1e3 - t);
  return s < 90 ? Math.round(s) + 's' : s < 5400 ? Math.round(s / 60) + 'm' : Math.round(s / 3600) + 'h';
};
const hhmm = t => {
  if (!t) return '';
  const d = new Date(t * 1000);
  return String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0');
};
const hhmmss = t => {
  if (!t) return '';
  const d = new Date(t * 1000);
  return String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0') + ':' + String(d.getSeconds()).padStart(2, '0');
};
const dm = sec => {
  sec = Math.max(0, Math.round(sec));
  return sec < 90 ? sec + 's' : sec < 5400 ? Math.round(sec / 60) + 'm' : (sec / 3600).toFixed(1) + 'h';
};
const dur = (a, b) => {
  const s = Math.max(0, Math.round(b - a));
  return s < 60 ? s + 's' : Math.round(s / 60) + 'm';
};
const col = n => {
  let h = 0;
  for (const c of String(n || '?')) h = (h * 31 + c.charCodeAt(0)) % 360;
  return `hsl(${h} 72% 72%)`;
};
const stCls = s => s === 'RUNNING' ? 'running' : s === 'PENDING' ? 'queued' : 'failed';

function renderMd(src) {
  const raw = String(src ?? '');
  if (window.marked && window.DOMPurify) {
    return window.DOMPurify.sanitize(window.marked.parse(raw), { USE_PROFILES: { html: true } });
  }
  return raw.replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c])).replace(/\n/g, '<br>');
}

/* Lucide icon renderer using vendored lucide.icons */
function Icon({ name, size = 18 }) {
  const ref = useRef(null);
  useEffect(() => {
    if (!ref.current || !window.lucide) return;
    ref.current.innerHTML = `<i data-lucide="${name}" style="width:${size}px;height:${size}px"></i>`;
    window.lucide.createIcons({ root: ref.current, attrs: { width: size, height: size, 'stroke-width': 1.9 } });
  }, [name, size]);
  return html`<span ref=${ref} style="display:inline-flex;align-items:center;justify-content:center" aria-hidden="true"></span>`;
}

/* Village role -> CC0 Kenney sprite & building mapping */
const ROLE_META = {
  lead:       { bldg: 'Town Hall', sprite: '/static/assets/tiles/dung_0097.png', roof: '/static/assets/tiles/town_0049.png' },
  debugger:   { bldg: 'Workshop',  sprite: '/static/assets/tiles/dung_0086.png', roof: '/static/assets/tiles/town_0052.png' },
  researcher: { bldg: 'Library',   sprite: '/static/assets/tiles/dung_0084.png', roof: '/static/assets/tiles/town_0048.png' },
  runner:     { bldg: 'Forge',     sprite: '/static/assets/tiles/dung_0096.png', roof: '/static/assets/tiles/town_0053.png' },
  designer:   { bldg: 'Studio',    sprite: '/static/assets/tiles/dung_0085.png', roof: '/static/assets/tiles/town_0050.png' },
};
function roleFor(name, roleStr) {
  const k = (name || '').toLowerCase();
  if (ROLE_META[k]) return ROLE_META[k];
  const r = (roleStr || '').toLowerCase();
  if (r.includes('debug')) return ROLE_META.debugger;
  if (r.includes('research')) return ROLE_META.researcher;
  if (r.includes('run')) return ROLE_META.runner;
  if (r.includes('design')) return ROLE_META.designer;
  if (r.includes('lead')) return ROLE_META.lead;
  return { bldg: 'Cottage', sprite: '/static/assets/tiles/dung_0098.png', roof: '/static/assets/tiles/town_0051.png' };
}

function skyPeriod() {
  const hr = new Date().getHours();
  if (hr >= 5 && hr < 8) return { cls: 'dawn', label: 'Dawn' };
  if (hr >= 8 && hr < 17) return { cls: 'day', label: 'Day' };
  if (hr >= 17 && hr < 20) return { cls: 'dusk', label: 'Dusk' };
  return { cls: 'night', label: 'Night' };
}

/* Tiny SVG progress ring for cluster towers */
function MiniRing({ pct }) {
  const r = 5, c = 2 * Math.PI * r;
  const off = c * (1 - Math.max(0, Math.min(100, pct)) / 100);
  return html`<svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">
    <circle cx="7" cy="7" r=${r} fill="none" stroke="rgba(255,255,255,0.14)" stroke-width="2" />
    <circle cx="7" cy="7" r=${r} fill="none" stroke="#5ea0ff" stroke-width="2"
      stroke-dasharray=${c} stroke-dashoffset=${off} transform="rotate(-90 7 7)" />
  </svg>`;
}

/* ---------- uPlot Quota Chart Component ---------- */
function QuotaChart({ history }) {
  const hostRef = useRef(null);
  const plotRef = useRef(null);

  useEffect(() => {
    if (!hostRef.current || !window.uPlot || history.ts.length < 2) return;
    const width = Math.max(260, hostRef.current.clientWidth || 320);
    const opts = {
      width,
      height: 150,
      scales: { x: { time: true }, y: { range: [0, 40] } },
      axes: [
        { stroke: '#687487', grid: { stroke: 'rgba(255,255,255,0.05)' }, ticks: { stroke: 'rgba(255,255,255,0.08)' }, font: '13px monospace' },
        { stroke: '#687487', grid: { stroke: 'rgba(255,255,255,0.05)' }, values: (u, vals) => vals.map(v => v + '%'), font: '13px monospace', size: 46 },
      ],
      series: [
        {},
        { label: 'Gemini wk%', stroke: '#5ea0ff', width: 2, fill: 'rgba(94,160,255,0.12)' },
        { label: 'Gemini 5h%', stroke: '#3ec97f', width: 1.5, dash: [4, 3] },
        { label: 'Claude wk%', stroke: '#e3ad42', width: 2 },
      ],
    };
    if (plotRef.current) plotRef.current.destroy();
    hostRef.current.innerHTML = '';
    plotRef.current = new window.uPlot(opts, [history.ts, history.gemWk, history.gem5h, history.claWk], hostRef.current);
    return () => { if (plotRef.current) { plotRef.current.destroy(); plotRef.current = null; } };
  }, [history.ts.length]);

  return html`<div class="uplot-wrap" ref=${hostRef}>
    ${history.ts.length < 2 ? html`<div class="empty-note">Collecting live quota samples (updates every 5s)…</div>` : null}
  </div>`;
}

/* ---------- Village View (Default Home Tab) ---------- */
function VillageView({ S, onJumpTab }) {
  const [selected, setSelected] = useState(null); // { type: 'agent'|'cluster', id: string }
  const sky = skyPeriod();
  const agents = S.agents || {};
  const tc = (S.truth || {}).clusters || {};
  const clusterNames = Object.keys(tc).length ? Object.keys(tc) : ['mycluster'];
  const allMsgs = [...(S.chat || []), ...(S.conv || [])].sort((a, b) => a.ts - b.ts);
  const runs = (S.lstat || {}).runs || [];
  const activeAgents = Object.values(agents).filter(a => a.status === 'working').length;

  function lastMsgFor(agentName) {
    for (let i = allMsgs.length - 1; i >= 0; i--) {
      if (allMsgs[i].from === agentName || allMsgs[i].to === agentName) return allMsgs[i];
    }
    return null;
  }

  function agentStateClass(st) {
    if (st === 'working') return 'st-working';
    if (st === 'error' || st === 'failed') return 'st-error';
    if (st === 'done') return 'st-done';
    return 'st-waiting';
  }
  function agentDot(st) {
    if (st === 'working') return 'running pulse';
    if (st === 'error' || st === 'failed') return 'failed';
    if (st === 'done') return 'done';
    return 'queued';
  }
  function stateFx(st) {
    if (st === 'working') return html`<span class="state-fx" title="working">✦</span>`;
    if (st === 'done') return html`<span class="state-fx" title="idle/done">zZ</span>`;
    if (st === 'error' || st === 'failed') return html`<span class="state-fx" title="error">☁</span>`;
    return null;
  }

  let detailCard = null;
  if (selected && selected.type === 'agent' && agents[selected.id]) {
    const a = agents[selected.id];
    const meta = roleFor(selected.id, a.role);
    const lm = lastMsgFor(selected.id);
    detailCard = html`<div class="card">
      <div class="card-hd">
        <span class="card-title">
          <img class="px" src=${meta.sprite} width="24" height="24" alt="" />
          <span>${selected.id}</span>
          <span class="micro">· ${meta.bldg}</span>
        </span>
        <span style="display:flex;gap:6px;align-items:center">
          <button class="btn-ghost" type="button" onClick=${() => onJumpTab('chat')}>Open Chat</button>
          <button class="btn-ghost" type="button" onClick=${() => setSelected(null)}>Close</button>
        </span>
      </div>
      <div class="row" style="margin-bottom:8px">
        <span class="sub"><i class="dot ${agentDot(a.status)}" style="margin-right:6px"></i>${a.status}${a.role ? ' · ' + a.role : ''}</span>
        <span class="micro mono">updated ${ago(a.updated)} ago</span>
      </div>
      <div class="sec-lbl">Current task</div>
      <div class="agent-task">${a.task || 'No active task'}</div>
      ${lm ? html`
        <div class="sec-lbl">Last message (${lm.from} → ${lm.to} · ${hhmm(lm.ts)})</div>
        <div class="sub" style="white-space:pre-wrap">${(lm.text || '').slice(0, 260)}${(lm.text || '').length > 260 ? '…' : ''}</div>
      ` : null}
      ${(selected.id === 'lead' || selected.id === 'runner') && runs.length ? html`
        <div class="sec-lbl">Active cluster runs</div>
        ${runs.slice(0, 3).map(r => {
          const hasTot = r.total && r.step != null;
          const p = hasTot ? Math.min(100, Math.round(100 * r.step / r.total)) : 0;
          return html`<div class="run-card">
            <div class="run-top"><span class="run-id">${r.id}</span><span class="run-pct">${hasTot ? p + '%' : 'init'}</span></div>
            <div class="bar ${hasTot ? '' : 'indet'}"><i style="width:${hasTot ? p : 35}%"></i></div>
            <div class="run-meta">
              <span>${hasTot ? `${r.step}/${r.total}` : 'starting…'}${r.bpc ? ` · bpc ${r.bpc}` : ''}</span>
              ${r.eta_s ? html`<span class="eta-badge">ETA ${dm(r.eta_s)}</span>` : null}
            </div>
          </div>`;
        })}
      ` : null}
    </div>`;
  } else if (selected && selected.type === 'cluster' && tc[selected.id]) {
    const c = tc[selected.id];
    const R = (c.runs || []).filter(r => r.state === 'running');
    detailCard = html`<div class="card">
      <div class="card-hd">
        <span class="card-title"><i class="dot ${c.error ? 'failed' : R.length ? 'running' : 'queued'}"></i>${selected.id} tower</span>
        <span style="display:flex;gap:6px">
          <button class="btn-ghost" type="button" onClick=${() => onJumpTab('jobs')}>All Jobs</button>
          <button class="btn-ghost" type="button" onClick=${() => setSelected(null)}>Close</button>
        </span>
      </div>
      ${c.error ? html`<div class="empty-note">${c.error}</div>` : html`
        <div class="micro mono" style="margin-bottom:8px">${(c.jobs || []).length} Slurm jobs · ${R.length} running · ${(c.queued_ids || []).length} queued</div>
        ${R.length ? R.map(r => {
          const hasTot = r.total && r.step != null;
          const p = hasTot ? Math.min(100, Math.round(100 * r.step / r.total)) : 0;
          return html`<div class="run-card">
            <div class="run-top"><span class="run-id">${r.id}</span><span class="run-pct">${hasTot ? p + '%' : 'init'}</span></div>
            <div class="bar ${hasTot ? '' : 'indet'}"><i style="width:${hasTot ? p : 35}%"></i></div>
            <div class="run-meta">
              <span>${hasTot ? `${r.step}/${r.total}` : 'starting…'}${r.bpc ? ` · bpc ${r.bpc}` : ''}</span>
              ${r.eta_s ? html`<span class="eta-badge">ETA ${dm(r.eta_s)}</span>` : null}
            </div>
          </div>`;
        }) : html`<div class="empty-note">No active runs on this cluster right now.</div>`}
      `}
    </div>`;
  }

  return html`
    <div class="village-card">
      <div class="sky ${sky.cls}">
        ${(sky.cls === 'night' || sky.cls === 'dusk') ? html`<div class="stars"></div>` : null}
        <div class="celestial"></div>
        <div class="sky-hud">
          <span class="sky-badge"><${Icon} name="sparkles" size=${13} /> Agent Village</span>
          <span class="sky-badge mono">${hhmm(S.now)} · ${sky.label}</span>
        </div>
        <div class="hill-bg"></div>
        <div class="hill-row">
          ${clusterNames.map(name => {
            const c = tc[name] || {};
            const R = c.error ? [] : (c.runs || []).filter(r => r.state === 'running');
            const isSel = selected && selected.type === 'cluster' && selected.id === name;
            return html`<button type="button" class="tower-btn ${isSel ? 'sel' : ''}" onClick=${() => setSelected({ type: 'cluster', id: name })}>
              <div class="tower-body">
                <div class="tower-wins">
                  ${[0, 1, 2, 3].map(i => html`<span class="twin ${c.error ? 'err' : i < R.length ? 'lit' : ''}"></span>`)}
                </div>
                <div class="tower-rings">
                  ${R.slice(0, 3).map(r => html`<${MiniRing} pct=${r.total && r.step != null ? Math.round(100 * r.step / r.total) : 12} />`)}
                </div>
              </div>
              <span class="tower-lbl">${name.replace('-gpu', '')}</span>
            </button>`;
          })}
        </div>
      </div>

      <div class="grounds">
        <div class="village-grid">
          ${Object.entries(agents).map(([name, a]) => {
            const meta = roleFor(name, a.role);
            const isSel = selected && selected.type === 'agent' && selected.id === name;
            return html`<button type="button" class="plot ${isSel ? 'sel' : ''}" onClick=${() => setSelected({ type: 'agent', id: name })}>
              <div class="plot-stage">
                <img class="px tree-px" src="/static/assets/tiles/town_0004.png" alt="" />
                <div class="bldg ${a.status === 'working' ? 'active' : ''}">
                  <div class="bldg-roof" style="background-image:url(${meta.roof})"></div>
                  <span class="bldg-sign">${meta.bldg}</span>
                  <div class="bldg-door"></div>
                </div>
                <div class="villager-wrap ${agentStateClass(a.status)}">
                  ${stateFx(a.status)}
                  <img class="px villager-img" src=${meta.sprite} alt=${name} />
                </div>
              </div>
              <span class="plot-name"><i class="dot ${agentDot(a.status)}"></i>${name}</span>
              <span class="plot-role">${a.status} · ${ago(a.updated)}</span>
            </button>`;
          })}
        </div>
      </div>
    </div>

    ${detailCard || html`<div class="kpis">
      <div class="kpi"><span class="kpi-val">${activeAgents}</span><span class="kpi-lbl">Agents working</span></div>
      <div class="kpi"><span class="kpi-val">${runs.length}</span><span class="kpi-lbl">Active runs</span></div>
      <div class="kpi"><span class="kpi-val">${Object.keys(agents).length}</span><span class="kpi-lbl">Villagers</span></div>
      <div class="kpi"><span class="kpi-val">${clusterNames.filter(n => !(tc[n] || {}).error).length}/${clusterNames.length}</span><span class="kpi-lbl">Clusters up</span></div>
    </div>
    <div class="micro" style="text-align:center;margin-bottom:12px">Tap any villager, building, or cluster tower above to inspect details.</div>`}
  `;
}

/* ---------- Jobs View (merges truth.clusters + jobs.clusters per-allocation tasks) ---------- */
function JobsView({ S }) {
  const T = S.truth || {}, cl = T.clusters || {};
  const jcl = (S.jobs || {}).clusters || {};
  const clusterNames = Array.from(new Set([...Object.keys(cl), ...Object.keys(jcl)]));
  let totalRuns = 0, totalJobs = 0, totalQueued = 0, totalIssues = 0;

  for (const name of clusterNames) {
    const c = cl[name] || {};
    const jc = jcl[name] || {};
    if (c.error && !(jc.jobs || []).length) continue;
    const runs = c.runs || [];
    const jTasks = (jc.jobs || []).reduce((n, x) => n + ((x.tasks || []).length), 0);
    totalRuns += Math.max(runs.filter(r => r.state === 'running').length, jTasks);
    totalJobs += Math.max((c.jobs || []).length, (jc.jobs || []).length);
    totalQueued += (c.queued_ids || []).length;
    totalIssues += runs.filter(r => r.state === 'stalled' || r.state === 'failed').length;
  }

  return html`
    <div class="kpis">
      <div class="kpi"><span class="kpi-val">${totalRuns}</span><span class="kpi-lbl">Running</span></div>
      <div class="kpi"><span class="kpi-val">${totalJobs}</span><span class="kpi-lbl">Slurm Jobs</span></div>
      <div class="kpi"><span class="kpi-val">${totalQueued}</span><span class="kpi-lbl">Queued</span></div>
      <div class="kpi"><span class="kpi-val" style="color:${totalIssues ? 'var(--bad)' : 'var(--tx-2)'}">${totalIssues}</span><span class="kpi-lbl">Issues</span></div>
    </div>
    <div class="grid">
      ${clusterNames.map(name => {
        const c = cl[name] || {};
        const jc = jcl[name] || {};
        const jJobs = jc.jobs || [];
        if (c.error && !jJobs.length) {
          return html`<div class="card" key=${name}>
            <div class="card-hd"><span class="card-title"><i class="dot failed"></i>${name}</span><span class="micro">offline</span></div>
            <div class="empty-note">${c.error}</div>
          </div>`;
        }
        const runs = c.runs || [];
        const R = runs.filter(r => r.state === 'running');
        const St = runs.filter(r => r.state === 'stalled');
        const Fl = runs.filter(r => r.state === 'failed');
        const Dn = runs.filter(r => r.state === 'done').sort((a, b) => a.age - b.age).slice(0, 4);
        const qCnt = (c.queued_ids || []).length;

        // Merge Slurm allocations from truth.jobs and jobs.json (attaching per-alloc tasks & task_counts)
        const allocs = [];
        const usedJobIds = new Set();
        for (const tj of (c.jobs || [])) {
          const match = jJobs.find(x => String(x.id) === String(tj.id)) || jJobs.find(x => x.name === tj.name && !usedJobIds.has(String(x.id)));
          if (match) usedJobIds.add(String(match.id));
          allocs.push({
            id: tj.id || (match && match.id),
            name: tj.name || (match && match.name),
            state: tj.state || (match && match.state),
            node: tj.node || (match && match.node),
            reason: tj.reason || (match && match.reason),
            left: tj.left || (match && match.time_left),
            tasks: (match && match.tasks) || [],
            task_counts: (match && match.task_counts) || null,
          });
        }
        for (const mj of jJobs) {
          if (usedJobIds.has(String(mj.id))) continue;
          allocs.push({
            id: mj.id, name: mj.name, state: mj.state, node: mj.node,
            reason: mj.reason, left: mj.time_left,
            tasks: mj.tasks || [], task_counts: mj.task_counts || null,
          });
        }

        const runById = {};
        for (const r of R) runById[r.id] = r;
        const shownTaskIds = new Set();
        const activeCount = Math.max(R.length, allocs.reduce((n, a) => n + a.tasks.length, 0));
        const dotCls = activeCount ? 'running' : allocs.length ? 'queued' : 'done';

        return html`<div class="card" key=${name}>
          <div class="card-hd">
            <span class="card-title"><i class="dot ${dotCls}"></i>${name}</span>
            <span class="micro mono">${allocs.length} job${allocs.length === 1 ? '' : 's'} · ${activeCount} run · ${qCnt} q</span>
          </div>
          ${allocs.length ? allocs.map(j => html`<div key=${String(j.id || j.name)} style="padding:4px 0">
            <div class="slurm-row">
              <span class="slurm-name"><i class="dot ${stCls(j.state)}"></i>${j.name}</span>
              <span class="micro mono">${j.node || j.reason || ''}${j.left ? ' · ' + j.left + ' left' : ''}</span>
            </div>
            ${j.tasks.map(t => {
              shownTaskIds.add(t.id);
              const tr = runById[t.id] || {};
              const p = t.pct != null ? Math.max(0, Math.min(100, Math.round(t.pct)))
                : (tr.total && tr.step != null ? Math.min(100, Math.round(100 * tr.step / tr.total)) : null);
              const metaTxt = t.note || (tr.total && tr.step != null ? `${tr.step}/${tr.total}${tr.bpc ? ' · bpc ' + tr.bpc : ''}` : 'starting…');
              return html`<div class="run-card" key=${`${j.id}-${t.id}`}>
                <div class="run-top"><span class="run-id">${t.id}</span><span class="run-pct">${p != null ? p + '%' : 'init'}</span></div>
                <div class="bar ${p != null ? '' : 'indet'}"><i style="width:${p != null ? p : 35}%"></i></div>
                <div class="run-meta">
                  <span>${metaTxt}</span>
                  ${(!/ETA/i.test(metaTxt) && tr.eta_s) ? html`<span class="eta-badge">ETA ${dm(tr.eta_s)}</span>` : null}
                </div>
              </div>`;
            })}
            ${(!j.tasks.length && j.task_counts && j.task_counts.note) ? html`<div class="micro" style="padding:2px 0 4px 16px">${j.task_counts.note}</div>` : null}
          </div>`) : html`<div class="empty-note">No active Slurm allocation</div>`}
          ${R.filter(r => !shownTaskIds.has(r.id)).map(r => {
            const hasTot = r.total && r.step != null;
            const p = hasTot ? Math.min(100, Math.round(100 * r.step / r.total)) : 0;
            return html`<div class="run-card" key=${r.id}>
              <div class="run-top"><span class="run-id">${r.id}</span><span class="run-pct">${hasTot ? p + '%' : 'init'}</span></div>
              <div class="bar ${hasTot ? '' : 'indet'}"><i style="width:${hasTot ? p : 35}%"></i></div>
              <div class="run-meta">
                <span>${hasTot ? `${r.step}/${r.total}` : 'starting…'}${r.bpc ? ` · bpc ${r.bpc}` : ''}</span>
                ${r.eta_s ? html`<span class="eta-badge">ETA ${dm(r.eta_s)}</span>` : null}
              </div>
            </div>`;
          })}
          ${St.map(r => html`<div class="run-card stalled" key=${r.id}><div class="run-top"><span class="run-id">${r.id}</span><span class="micro" style="color:var(--warn)">stalled</span></div><div class="sub">${r.why || 'No recent progress'}</div></div>`)}
          ${Fl.map(r => html`<div class="run-card failed" key=${r.id}><div class="run-top"><span class="run-id">${r.id}</span><span class="micro" style="color:var(--bad)">failed · ${Math.round((r.age || 0) / 60)}m ago</span></div><div class="sub">${r.why || 'Exited with error'}</div></div>`)}
          ${Dn.length ? html`<div class="sec-lbl">Recently done</div>${Dn.map(r => html`<div class="done-row" key=${r.id}><span class="done-id"><i class="dot done"></i>${r.id}</span><span class="micro mono">${r.bpc != null ? 'bpc ' + r.bpc : ''}${r.peak_gb ? ' · ' + r.peak_gb + 'G' : ''}</span></div>`)}` : null}
        </div>`;
      })}
    </div>
  `;
}

/* ---------- Quota & Links View (Claude 15% + Gemini 32% caps + uPlot + Cluster SSH links) ---------- */
function resetText(iso) {
  if (!iso) return '';
  const t = Date.parse(iso);
  if (!t || t < 1e11) return '';
  const ms = t - Date.now();
  const d = new Date(t);
  const when = d.toLocaleString([], { weekday: 'short', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
  if (ms <= 0) return 'reset due (' + when + ')';
  const h = Math.floor(ms / 3600000), m = Math.floor((ms % 3600000) / 60000);
  const left = h >= 48 ? Math.floor(h / 24) + 'd ' + (h % 24) + 'h' : h > 0 ? h + 'h ' + m + 'm' : m + 'm';
  return 'resets in ' + left + ' · ' + when;
}
function QuotaView({ S, quotaHistory, stale, netErr, ageMin }) {
  const [notifPerm, setNotifPerm] = useState(() => (typeof Notification !== 'undefined' ? Notification.permission : 'unsupported'));
  const s = S.status || {};
  const rows = s.quota || [];
  const socks = s.sockets || [];
  const claudeRows = rows.filter(x => /claude/i.test(x.label));
  const geminiRows = rows.filter(x => /gemini/i.test(x.label));

  async function enableNotifs() {
    if (typeof Notification === 'undefined') return;
    try {
      const p = await Notification.requestPermission();
      setNotifPerm(p);
    } catch (e) {}
  }

  const clusterDesc = {
  };

  function QuotaBar({ item, capPct }) {
    const val = Math.max(0, Math.min(100, Number(item.used) || 0));
    const over = capPct && val >= capPct;
    return html`<div class="quota-item">
      <div class="row" style="margin-bottom:14px">
        <span style="font-size:14px">${item.label}</span>
        <b class="mono" style="color:${over ? 'var(--warn)' : 'var(--tx)'}">${val}%</b>
      </div>
      ${resetText(item.resets_at) ? html`<div class="micro mono" style="margin:-8px 0 10px;color:var(--tx-3)">${resetText(item.resets_at)}</div>` : null}
      <div class="bar ${over ? 'over' : ''}">
        <i style="width:${val}%"></i>
        ${capPct ? html`<span class="bar-cap" style="left:${capPct}%"><span class="bar-cap-lbl">cap ${capPct}%</span></span>` : null}
      </div>
    </div>`;
  }

  return html`
    ${(netErr || stale) ? html`<div style="margin-bottom:12px">
      <span class="warn-pill ${netErr ? 'err' : ''}">${netErr ? 'Server offline — retrying' : `Jobs data is ${ageMin}m old`}</span>
    </div>` : null}
    <div class="grid">
      <div class="card">
        <h2><span>Claude quota</span><span class="micro mono">weekly cap 15%</span></h2>
        ${claudeRows.length ? claudeRows.map(x => html`<${QuotaBar} item=${x} capPct=${/weekly/i.test(x.label) ? 15 : null} />`)
          : html`<div class="empty-note">Claude quota unavailable</div>`}
      </div>
      <div class="card">
        <h2><span>Gemini quota</span><span class="micro mono">weekly cap 32%</span></h2>
        ${geminiRows.length ? geminiRows.map(x => html`<${QuotaBar} item=${x} capPct=${/weekly/i.test(x.label) ? 32 : null} />`)
          : html`<div class="empty-note">Gemini quota unavailable</div>`}
      </div>
    </div>
    <div class="card" style="margin-top:12px">
      <h2><span>Cluster SSH links (${s.host || 'local'})</span><span class="micro mono">${socks.length} active · checked ${ago(s.time)} ago</span></h2>
      <div class="sub" style="margin-bottom:10px">Shared SSH sockets kept open on this machine so the lead can check and launch cluster runs without re-authenticating.</div>
      ${socks.length ? html`<div style="display:flex;flex-direction:column;gap:8px">
        ${socks.map(x => html`<div class="row" style="flex-wrap:wrap;gap:8px">
          <span class="sock-pill"><i class="dot running"></i>${x}</span>
          <span class="sub" style="flex:1;min-width:200px">${clusterDesc[x] || `Active shared SSH tunnel to ${x}`}</span>
        </div>`)}
      </div>` : html`<div class="empty-note">No cluster SSH tunnels currently open.</div>`}
    </div>
    <div class="card" style="margin-top:12px">
      <h2><span>Browser notifications</span><span class="micro mono">${notifPerm}</span></h2>
      <div class="row" style="flex-wrap:wrap;gap:10px">
        <span class="sub" style="flex:1;min-width:220px">Show OS/browser popups when a GPU run or batch finishes (in-page toasts always work).</span>
        ${notifPerm === 'default'
          ? html`<button type="button" id="btn-enable-notifs" class="btn-ghost" onClick=${enableNotifs}>Enable notifications</button>`
          : notifPerm === 'granted'
            ? html`<span class="sock-pill"><i class="dot running"></i>Enabled</span>`
            : html`<span class="micro">${notifPerm === 'denied' ? 'Blocked in browser settings' : 'Not supported in this browser'}</span>`}
      </div>
    </div>
    <div class="card" style="margin-top:12px">
      <h2><span>Live quota telemetry (uPlot)</span><span class="micro mono">${quotaHistory.ts.length} pts</span></h2>
      <${QuotaChart} history=${quotaHistory} />
    </div>
  `;
}

/* ---------- Mini Village Sidebar (Desktop Chat >=1024px & Mobile Toggle) ---------- */
function MiniVillage({ S, feed, filt, onSelectAgent, onExpandLive }) {
  const agents = S.agents || {};
  const names = Object.keys(agents);
  const now = S.now || Date.now() / 1e3;
  const tc = (S.truth || {}).clusters || {};

  // Place lead (Town Hall) at center, others cleanly around it
  const others = names.filter(n => n !== 'lead');
  const slots = [
    [22, 22], [78, 22],
    [22, 80], [78, 80],
    [50, 84], [18, 52], [82, 52],
  ];
  const pos = {};
  if (agents.lead) pos.lead = [50, 48];
  others.forEach((n, idx) => {
    pos[n] = slots[idx % slots.length];
  });

  // Recent agent-to-agent messages in last 10 minutes
  const recentWindow = 600;
  const recentMsgs = (S.chat || []).filter(m =>
    m.ts && (now - m.ts) <= recentWindow &&
    pos[m.from] && (pos[m.to] || m.to === 'all')
  );

  // Deduplicate active directed edges (keep most recent per pair)
  const edgeMap = {};
  const lastTagByAgent = {};
  for (const m of recentMsgs) {
    const targets = m.to === 'all' ? Object.keys(pos).filter(k => k !== m.from) : [m.to];
    for (const tgt of targets) {
      if (!pos[tgt] || tgt === m.from) continue;
      edgeMap[m.from + '->' + tgt] = { from: m.from, to: tgt, kind: m.kind || 'msg', ts: m.ts, text: m.text || '' };
    }
    lastTagByAgent[m.from] = { to: m.to, kind: m.kind || 'msg', ts: m.ts };
  }
  const edges = Object.values(edgeMap).sort((a, b) => b.ts - a.ts).slice(0, 6);

  function dotCls(st) {
    if (st === 'working') return 'running pulse';
    if (st === 'error' || st === 'failed') return 'failed';
    if (st === 'done') return 'done';
    return 'queued';
  }
  function stateCls(st) {
    if (st === 'working') return 'st-working';
    if (st === 'error' || st === 'failed') return 'st-error';
    if (st === 'done') return 'st-done';
    return 'st-waiting';
  }

  const selAgent = filt && agents[filt] ? agents[filt] : null;

  return html`<div class="mv-stack">
  <div class="mv-card">
    <div class="mv-hd">
      <span class="mv-hd-title"><${Icon} name="sparkles" size=${14} /> Live Village</span>
      <span class="micro mono">${Object.values(agents).filter(a => a.status === 'working').length} working</span>
    </div>

    <div class="mv-clusters">
      ${Object.entries(tc).map(([n, c]) => {
        const r = c.error ? -1 : (c.runs || []).filter(x => x.state === 'running').length;
        const d = r > 0 ? 'running' : r < 0 ? 'failed' : 'queued';
        return html`<span class="mv-cl"><i class="dot ${d}" style="width:6px;height:6px;box-shadow:none"></i>${n.replace('-gpu', '')} ${r < 0 ? '—' : r}</span>`;
      })}
    </div>

    <div class="mv-stage">
      <svg class="mv-svg" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
        ${edges.map(e => {
          const [x1, y1] = pos[e.from];
          const [x2, y2] = pos[e.to];
          const mx = (x1 + x2) / 2;
          const my = (y1 + y2) / 2 - 7;
          const isRes = e.kind === 'result';
          // 3 tiny footsteps walking toward Town Hall when a result is posted
          const steps = isRes ? [0.28, 0.5, 0.72] : [];
          return html`<g key=${e.from + '->' + e.to}>
            <path class="mv-arc ${isRes ? 'res' : ''}" d=${`M ${x1} ${y1} Q ${mx} ${my} ${x2} ${y2}`} />
            ${steps.map((t, i) => {
              const fx = (1 - t) * (1 - t) * x1 + 2 * (1 - t) * t * mx + t * t * x2;
              const fy = (1 - t) * (1 - t) * y1 + 2 * (1 - t) * t * my + t * t * y2;
              return html`<circle class="mv-foot" cx=${fx} cy=${fy} r="1.25" style=${`animation-delay:${i * 0.35}s`} />`;
            })}
          </g>`;
        })}
      </svg>

      ${names.map(name => {
        const a = agents[name];
        const [x, y] = pos[name] || [50, 50];
        const meta = roleFor(name, a.role);
        const isSel = filt === name;
        const tag = lastTagByAgent[name];
        const shortTask = (a.task || a.status || '').slice(0, 44);
        const tipTitle = `${name} (${meta.bldg}) — ${a.status}: ${a.task || 'No active task'}`;
        return html`<button type="button" key=${name}
          class="mv-node ${stateCls(a.status)} ${isSel ? 'sel' : ''} ${name === 'lead' ? 'hub' : ''}"
          style=${`left:${x}%;top:${y}%`}
          title=${tipTitle}
          onClick=${() => onSelectAgent(isSel ? 'all' : name)}>
          <div class="mv-sprite-row">
            <span class="mv-bldg-mini ${a.status === 'working' ? 'lit' : ''}">
              <i style=${`background-image:url(${meta.roof})`}></i>
            </span>
            <img class="px mv-vimg" src=${meta.sprite} alt=${name} />
            ${tag ? html`<span class="mv-bubble-tag ${tag.kind === 'result' ? 'res' : ''}">${tag.kind === 'result' ? '✓→' + tag.to : '💬→' + tag.to}</span>` : null}
          </div>
          <span class="mv-name"><i class="dot ${dotCls(a.status)}" style="width:6px;height:6px"></i>${name}</span>
          <span class="mv-task">${shortTask}</span>
          <div class="mv-tip">
            <div class="row" style="margin-bottom:4px"><b>${name}</b><span class="micro">${meta.bldg} · ${a.status}</span></div>
            <div class="sub" style="font-size:13.5px">${(a.task || 'No active task').slice(0, 140)}</div>
            <div class="micro mono" style="margin-top:4px">updated ${ago(a.updated)} ago · click to filter</div>
          </div>
        </button>`;
      })}
    </div>

    <div class="mv-foot-card">
      ${selAgent ? html`
        <div class="row" style="margin-bottom:4px">
          <span><b>${filt}</b> <span class="micro">· ${selAgent.status}</span></span>
          <button class="btn-ghost" type="button" onClick=${() => onSelectAgent('all')}>Show all</button>
        </div>
        <div class="sub">${selAgent.task || 'No active task'}</div>
      ` : html`<div class="micro">Click a villager to filter chat & inspect its task. Hover for details.</div>`}
    </div>
  </div>

  <div class="mv-feed-box">
    <div class="mv-feed-hd">
      <span class="micro" style="font-weight:650;color:var(--tx-2)">Live feed${filt && filt !== 'all' ? ' · ' + filt : ''}</span>
      ${onExpandLive ? html`<button class="btn-ghost" id="btn-expand-live" type="button" style="gap:6px" onClick=${onExpandLive}><${Icon} name="maximize-2" size=${14} /> Expand</button>` : null}
    </div>
    <div class="mv-feed-scroll">
      ${(() => {
        const evs = ((feed || {}).events || []).filter(e => !filt || filt === 'all' || e.agent === filt || e.to === filt).slice(-20);
        if (!evs.length) return html`<div class="micro">Waiting for live activity…</div>`;
        return evs.map((e, idx) => html`<div class="mv-feed-line" key=${`${e.ts}-${idx}`}>
          <b style="color:${col(e.agent)}">${e.agent}</b>${e.to ? html` → <b style="color:${col(e.to)}">${e.to}</b>` : ''}: ${e.text}${e.count > 1 ? html`<span class="live-cnt">×${e.count}</span>` : null}
        </div>`);
      })()}
    </div>
  </div>
  </div>`;
}

/* ---------- Robust Auto-Scroll Hook (useLayoutEffect + rAF + ResizeObserver, 80px threshold) ---------- */
function useAutoScroll(listRef, sig, resetKey, forceNonce) {
  const [hasNew, setHasNew] = useState(false);
  const stickRef = useRef(true);
  const progUntilRef = useRef(0);
  const prevSigRef = useRef(null);

  const getScrollEl = () => document.scrollingElement || document.documentElement;
  const distFromBottom = () => {
    const el = getScrollEl();
    return Math.max(0, el.scrollHeight - (el.scrollTop + window.innerHeight));
  };
  const jumpToBottom = (smooth = false) => {
    const el = getScrollEl();
    progUntilRef.current = performance.now() + (smooth ? 420 : 160);
    stickRef.current = true;
    setHasNew(false);
    if (smooth) {
      window.scrollTo({ top: el.scrollHeight, behavior: 'smooth' });
    } else {
      el.scrollTop = el.scrollHeight;
      requestAnimationFrame(() => {
        const el2 = getScrollEl();
        progUntilRef.current = performance.now() + 140;
        el2.scrollTop = el2.scrollHeight;
      });
    }
  };

  useEffect(() => {
    const onScroll = () => {
      if (performance.now() < progUntilRef.current) return;
      const near = distFromBottom() <= 80;
      stickRef.current = near;
      if (near) setHasNew(false);
    };
    window.addEventListener('scroll', onScroll, { passive: true });
    let ro = null;
    if (typeof ResizeObserver !== 'undefined' && listRef.current) {
      ro = new ResizeObserver(() => {
        if (stickRef.current) {
          const el = getScrollEl();
          progUntilRef.current = performance.now() + 140;
          el.scrollTop = el.scrollHeight;
        }
      });
      ro.observe(listRef.current);
    }
    const t0 = setTimeout(() => { if (stickRef.current) jumpToBottom(false); }, 60);
    return () => {
      clearTimeout(t0);
      window.removeEventListener('scroll', onScroll);
      if (ro) ro.disconnect();
    };
  }, []);

  useLayoutEffect(() => {
    if (prevSigRef.current === null) {
      prevSigRef.current = sig;
      jumpToBottom(false);
      return;
    }
    if (prevSigRef.current !== sig) {
      prevSigRef.current = sig;
      if (stickRef.current || distFromBottom() <= 80) {
        jumpToBottom(false);
      } else {
        setHasNew(true);
      }
    }
  }, [sig]);

  useLayoutEffect(() => {
    jumpToBottom(false);
  }, [resetKey, forceNonce]);

  return { hasNew, jumpToBottom };
}

/* ---------- Fixed Compose Bar (persistent draft + mobile compact recipient popover + visualViewport) ---------- */
function ComposeBar({ agents, to, setTo, onSent }) {
  // draft lives HERE (not in the App) so typing re-renders only this bar, not the whole page
  const [txt, setTxtL] = useState(() => _readSess('draft', ''));
  const saveT = useRef(null);
  const setTxt = v => { setTxtL(v); clearTimeout(saveT.current); saveT.current = setTimeout(() => _writeSess('draft', v), 300); };
  useEffect(() => () => { clearTimeout(saveT.current); }, []);
  const [sending, setSending] = useState(false);
  const [popOpen, setPopOpen] = useState(false);
  const outerRef = useRef(null);
  const txtRef = useRef(null);
  const focusedRef = useRef(false);
  const recipients = ['lead', 'all', ...Object.keys(agents || {}).filter(a => a !== 'lead')];

  useEffect(() => {
    const vv = window.visualViewport;
    const syncKb = () => {
      const isPhone = window.innerWidth < 768;
      let kb = 0;
      if (vv) {
        kb = Math.max(0, Math.round(window.innerHeight - (vv.height + vv.offsetTop)));
      }
      const open = isPhone && (kb > 60 || focusedRef.current);
      document.documentElement.style.setProperty('--kb', kb + 'px');
      document.body.classList.toggle('kb-open', open);
      if (outerRef.current) {
        if (open) outerRef.current.style.bottom = kb > 0 ? (kb + 'px') : '';
        else outerRef.current.style.bottom = '';
      }
    };
    syncKb();
    window.addEventListener('resize', syncKb);
    if (vv) {
      vv.addEventListener('resize', syncKb);
      vv.addEventListener('scroll', syncKb);
    }
    return () => {
      window.removeEventListener('resize', syncKb);
      if (vv) {
        vv.removeEventListener('resize', syncKb);
        vv.removeEventListener('scroll', syncKb);
      }
      document.documentElement.style.setProperty('--kb', '0px');
      document.body.classList.remove('kb-open');
    };
  }, []);

  function onFocusTxt() {
    focusedRef.current = true;
    const kick = () => {
      const vv = window.visualViewport;
      const isPhone = window.innerWidth < 768;
      const kb = vv ? Math.max(0, Math.round(window.innerHeight - (vv.height + vv.offsetTop))) : 0;
      const open = isPhone && (kb > 60 || focusedRef.current);
      document.documentElement.style.setProperty('--kb', kb + 'px');
      document.body.classList.toggle('kb-open', open);
      if (outerRef.current) outerRef.current.style.bottom = (open && kb > 0) ? (kb + 'px') : '';
      if (txtRef.current) {
        try { txtRef.current.scrollIntoView({ block: 'nearest', inline: 'nearest' }); } catch (e) {}
      }
    };
    kick();
    setTimeout(kick, 80);
    setTimeout(kick, 300);
  }
  function onBlurTxt() {
    focusedRef.current = false;
    setTimeout(() => {
      const vv = window.visualViewport;
      const kb = vv ? Math.max(0, Math.round(window.innerHeight - (vv.height + vv.offsetTop))) : 0;
      if (!focusedRef.current && kb <= 60) {
        document.documentElement.style.setProperty('--kb', '0px');
        document.body.classList.remove('kb-open');
        if (outerRef.current) outerRef.current.style.bottom = '';
      }
    }, 120);
  }

  async function sendMsg() {
    const body = txt.trim();
    if (!body || sending) return;
    setSending(true);
    setTxt('');
    setPopOpen(false);
    try {
      const r = await fetch('/api/post', { method: 'POST', body: JSON.stringify({ to, text: body, project: window.PROJECT || 'main' }) });
      if (!r.ok) throw new Error('send failed');
      onSent();
    } catch (e) {
      setTxt(body);
    } finally {
      setSending(false);
    }
  }

  return html`<div class="compose-outer" ref=${outerRef}>
    <div class="compose-slot">
      <div class="compose">
        <button type="button" id="to-btn" class="to-mob-btn ${popOpen ? 'on' : ''}" aria-label="Choose recipient" onClick=${() => setPopOpen(p => !p)}>
          <span>@${to}</span><span>▾</span>
        </button>
        ${popOpen ? html`<div class="to-pop" id="to-pop" role="listbox" aria-label="Recipient">
          ${recipients.map(n => html`<button type="button" class="to-opt ${to === n ? 'on' : ''}" onClick=${() => { setTo(n); setPopOpen(false); }}>
            <span>${n === 'lead' ? 'lead (Claude/pi)' : n}</span>
            ${to === n ? html`<span>✓</span>` : null}
          </button>`)}
        </div>` : null}
        <select id="to" value=${to} onChange=${e => setTo(e.target.value)} aria-label="Recipient">
          ${recipients.map(n => html`<option value=${n}>${n === 'lead' ? 'lead (Claude/pi)' : n}</option>`)}
        </select>
        <textarea id="txt" ref=${txtRef} rows="1" enterkeyhint="send" placeholder="Message ${to}…" value=${txt}
          onFocus=${onFocusTxt} onBlur=${onBlurTxt}
          onInput=${e => setTxt(e.target.value)}
          onKeyDown=${e => {
            if (e.isComposing || e.keyCode === 229) return;
            if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendMsg(); }
          }}></textarea>
        <button class="send" id="send" type="button" disabled=${sending} aria-label="Send message" onClick=${sendMsg}>
          <span class="send-lbl">Send</span><${Icon} name="send" size=${16} />
        </button>
      </div>
    </div>
  </div>`;
}

/* ---------- Expandable Fullscreen Live Activity Overlay (Stable per-agent cards, pause, tap-to-expand last 5) ---------- */
function LiveOverlay({ feed, agents, onClose }) {
  const [filt, setFilt] = useState('all');
  const [paused, setPaused] = useState(false);
  const [frozenFeed, setFrozenFeed] = useState(null);
  const [openMap, setOpenMap] = useState({});

  useEffect(() => {
    const onKey = e => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const activeFeed = paused && frozenFeed ? frozenFeed : feed;
  const fAgents = (activeFeed && activeFeed.agents) || {};
  const sAgents = agents || {};
  const now = (activeFeed && activeFeed.now) || Date.now() / 1e3;
  const allEvents = (activeFeed && activeFeed.events) || [];
  const agentNames = Array.from(new Set(['lead', ...Object.keys(sAgents), ...Object.keys(fAgents)]));
  const visibleAgents = filt === 'all' ? agentNames : agentNames.filter(n => n === filt);

  const togglePause = () => {
    if (!paused) { setFrozenFeed(feed); setPaused(true); }
    else { setPaused(false); setFrozenFeed(null); }
  };
  const toggleOpen = n => setOpenMap(prev => ({ ...prev, [n]: !prev[n] }));

  function dotFor(st) {
    if (st === 'working') return 'running pulse';
    if (st === 'error' || st === 'failed') return 'failed';
    if (st === 'done') return 'done';
    return 'queued';
  }

  return html`<div class="live-overlay" id="live-overlay" role="dialog" aria-label="Live Activity Feed">
    <div class="live-overlay-hd">
      <div class="live-overlay-hd-in">
        <span class="card-title"><${Icon} name="radio" size=${17} /> Live Activity</span>
        <span style="display:flex;gap:8px;align-items:center">
          <button type="button" id="btn-live-pause" class="btn-ghost" style=${paused ? 'border-color:var(--acc-border);color:var(--acc)' : ''} onClick=${togglePause}>
            ${paused ? 'Resume' : 'Pause'}
          </button>
          <button type="button" id="btn-back-chat" class="btn-ghost" style="gap:6px" onClick=${onClose}>
            <${Icon} name="arrow-left" size=${15} /> Back
          </button>
        </span>
      </div>
    </div>
    <div class="live-overlay-body">
      <div class="live-overlay-in">
        <div class="chips" id="live-chips">
          <span class="chip ${filt === 'all' ? 'on' : ''}" onClick=${() => setFilt('all')}>all</span>
          ${agentNames.map(n => {
            const st = (fAgents[n] && fAgents[n].status) || (sAgents[n] && sAgents[n].status) || 'idle';
            return html`<span class="chip ${filt === n ? 'on' : ''}" style=${filt === n ? `border-color:${col(n)};color:${col(n)}` : ''} onClick=${() => setFilt(n)}>
              <i class="dot ${dotFor(st)}" style="width:7px;height:7px"></i>
              <span>${n}</span>
            </span>`;
          })}
        </div>

        <div id="live-feed" style="display:flex;flex-direction:column;gap:10px">
          ${visibleAgents.map(name => {
            const fa = fAgents[name] || {};
            const sa = sAgents[name] || {};
            const status = fa.status || sa.status || 'idle';
            const task = (fa.task || sa.task || '').trim();
            const cleanAct = fa.action_clean || '';
            const prog = fa.progress || '';
            const stale = !!fa.stale;
            const doneLine = status === 'done' ? (fa.done_line || (task ? 'done: ' + task.split(/\s+/).slice(0, 8).join(' ') : '')) : '';
            const ageTs = fa.status_ts || sa.updated || 0;
            const isOpen = !!openMap[name];
            const last5 = isOpen ? allEvents.filter(e => e.agent === name || e.to === name).slice(-5).reverse() : [];
            const headline = (status === 'done' && doneLine) ? doneLine
              : (fa.prefer_term && cleanAct) ? `${cleanAct}${task ? ' · ' + task : ''}`
              : (task || cleanAct || status);

            return html`<div class="card" key=${name} style="margin-bottom:0;padding:14px">
              <button type="button" style="width:100%;background:none;border:0;padding:0;text-align:left;cursor:pointer;color:var(--tx);display:flex;flex-direction:column;gap:6px;min-height:44px" onClick=${() => toggleOpen(name)}>
                <div class="row" style="flex-wrap:wrap;gap:8px">
                  <span style="display:inline-flex;align-items:center;gap:8px;font-size:15px;font-weight:650">
                    <i class="dot ${dotFor(status)}"></i>
                    <span style="color:${col(name)}">${name}</span>
                    <span class="micro">${status}</span>
                  </span>
                  <span style="display:inline-flex;align-items:center;gap:6px">
                    ${prog ? html`<span class="ag-prog">${prog}</span>` : null}
                    ${stale ? html`<span class="ag-stale">stale</span>` : null}
                    <span class="micro mono">${ageTs ? dm(now - ageTs) : ''} ${isOpen ? '▴' : '▾'}</span>
                  </span>
                </div>
                <div style="font-size:14.5px;line-height:1.45;color:var(--tx-2);word-break:break-word">${headline}</div>
              </button>
              ${isOpen ? html`<div class="ag-exp" style="margin-top:10px;border-radius:var(--r-sm);padding:10px 12px">
                <div class="micro" style="margin-bottom:4px">Last 5 events (newest first)</div>
                ${last5.length ? last5.map((e, i) => html`<div class="ag-exp-ev" style="font-size:14px;padding:3px 0" key=${`${e.ts}-${i}`}>
                  <span class="micro mono">${hhmmss(e.ts)}</span> ${e.to ? html`<b style="color:${col(e.agent)}">${e.agent}</b> → <b style="color:${col(e.to)}">${e.to}</b>: ` : ''}${e.text}${e.count > 1 ? html` <span class="live-cnt">×${e.count}</span>` : null}
                </div>`) : html`<div class="micro">No recent events recorded yet.</div>`}
              </div>` : null}
            </div>`;
          })}
        </div>
      </div>
    </div>
  </div>`;
}

/* ---------- Compact Per-Agent Live Activity Strip inside Chat (Round 13) ---------- */
function AgentActivityStrip({ S, feed }) {
  const [openAg, setOpenAg] = useState(null);
  const fAgents = (feed && feed.agents) || {};
  const sAgents = S.agents || {};
  const names = Array.from(new Set([...Object.keys(sAgents), ...Object.keys(fAgents)]));
  const events = (feed && feed.events) || [];
  const now = (feed && feed.now) || S.now || Date.now() / 1e3;

  function dotFor(st) {
    if (st === 'working') return 'running pulse';
    if (st === 'error' || st === 'failed') return 'failed';
    if (st === 'done') return 'done';
    return 'queued';
  }

  return html`<div class="ag-strip" id="ag-strip" aria-label="Agent live activity">
    ${names.map(name => {
      const fa = fAgents[name] || {};
      const sa = sAgents[name] || {};
      const status = fa.status || sa.status || 'idle';
      const task = (fa.task || sa.task || '').trim();
      const act = fa.action_clean || '';
      const prog = fa.progress || '';
      const stale = !!fa.stale;
      const doneLine = status === 'done' ? (fa.done_line || (task ? 'done: ' + task.split(/\s+/).slice(0, 8).join(' ') : '')) : '';
      const elapsedTs = fa.status_ts || sa.updated || 0;
      const msgTs = fa.last_msg_ts || 0;
      const preferTerm = !!fa.prefer_term && act;
      const isOpen = openAg === name;
      const last5 = isOpen ? events.filter(e => e.agent === name || e.to === name).slice(-5).reverse() : [];

      let summary;
      if (status === 'done' && doneLine && !preferTerm) {
        summary = html`<span>${doneLine}</span>`;
      } else if (preferTerm) {
        summary = html`<span class="ag-row-act">${act}</span>${task ? html` · <span>${task}</span>` : null}`;
      } else {
        summary = html`<span>${task || status}</span>${act ? html` · <span class="ag-row-act">${act}</span>` : null}`;
      }

      return html`<div class="ag-row" key=${name}>
        <button type="button" class="ag-row-btn" onClick=${() => setOpenAg(isOpen ? null : name)}>
          <i class="dot ${dotFor(status)}"></i>
          <span class="ag-row-name" style="color:${col(name)}">${name}</span>
          <span class="ag-row-mid">${summary}</span>
          ${prog ? html`<span class="ag-prog">${prog}</span>` : null}
          ${stale ? html`<span class="ag-stale">stale</span>` : null}
          <span class="ag-row-meta">${elapsedTs ? dm(now - elapsedTs) : ''}${msgTs ? ` · msg ${ago(msgTs)}` : ''} ${isOpen ? '▴' : '▾'}</span>
        </button>
        ${isOpen ? html`<div class="ag-exp">
          ${last5.length ? last5.map((e, i) => html`<div class="ag-exp-ev" key=${`${e.ts}-${i}`}>
            <span class="micro mono">${hhmmss(e.ts)}</span> ${e.to ? html`<b style="color:${col(e.agent)}">${e.agent}</b> → <b style="color:${col(e.to)}">${e.to}</b>: ` : ''}${e.text}${e.count > 1 ? html` <span class="live-cnt">×${e.count}</span>` : null}
          </div>`) : html`<div class="micro">No recent terminal or chat events yet.</div>`}
        </div>` : null}
      </div>`;
    })}
  </div>`;
}

/* ---------- Chat View (Marked + DOMPurify + DaisyUI bubble pattern + Desktop MiniVillage) ---------- */
function ChatView({ S, feed, onExpandLive, onDebrief, sendNonce }) {
  const [filt, setFilt] = useState('all');
  const [showRes, setShowRes] = useState(false);
  const [showMobVillage, setShowMobVillage] = useState(false);
  const [openMap, setOpenMap] = useState({});
  const feedRef = useRef(null);

  const toggle = k => setOpenMap(prev => ({ ...prev, [k]: !prev[k] }));

  const gs = {};
  (S.act || []).forEach(x => { (gs[x.turn] = gs[x.turn] || { turn: x.turn, ts: x.ts, steps: [] }).steps.push(x); });
  const works = (filt === 'all' || filt === 'lead') ? Object.values(gs).map(g => ({ work: g, ts: g.ts - 0.001 })) : [];
  const all = [...(S.chat || []), ...(S.conv || []), ...works].sort((a, b) => a.ts - b.ts);
  const rows = all.filter(m => m.work || ((showRes || (m.kind !== 'result' && m.kind !== 'status')) && (filt === 'all' || m.from === filt || m.to === filt)));
  const isWorking = S.lead === 'working';

  const lastRowTs = rows.length ? (rows[rows.length - 1].ts || 0) : 0;
  const feedSig = `${rows.length}|${lastRowTs}|${(S.act || []).length}|${isWorking ? 1 : 0}`;
  const { hasNew, jumpToBottom } = useAutoScroll(feedRef, feedSig, `${filt}|${showRes}`, sendNonce);

  const names = ['all', 'user', 'lead', ...Object.keys(S.agents || {}).filter(a => a !== 'lead')];

  return html`
    <div class="chat-layout">
      <div class="chat-main">
        <div class="chips" id="chips">
          ${names.map(n => html`<span class="chip ${filt === n ? 'on' : ''}" onClick=${() => setFilt(n)}>${n}</span>`)}
          <span class="chip ${showRes ? 'on' : ''}" onClick=${() => setShowRes(!showRes)}>status + results</span>
          <span class="chip mob-v-toggle ${showMobVillage ? 'on' : ''}" onClick=${() => setShowMobVillage(!showMobVillage)}>
            <${Icon} name="sparkles" size=${13} /> Village
          </span>
        </div>

        <aside class="mini-village-aside ${showMobVillage ? 'mob-open' : ''}" style="display:${showMobVillage ? 'block' : ''}" id="mv-mobile-slot">
          ${showMobVillage ? html`<${MiniVillage} S=${S} feed=${feed} filt=${filt} onSelectAgent=${setFilt} onExpandLive=${onExpandLive} />` : null}
        </aside>

        <${AgentActivityStrip} S=${S} feed=${feed} />

        <div id="feed" ref=${feedRef}>
          ${rows.length ? rows.map(m => {
            if (m.work) {
              const g = m.work, key = 'w' + g.turn, op = !!openMap[key];
              const run = g.steps.some(x => !x.done);
              const fail = g.steps.filter(x => x.err).length;
              const end = g.steps.reduce((mx, x) => Math.max(mx, x.end || x.ts), g.steps[0].ts);
              return html`<div class="wl" key=${key}>
                <div class="hd" onClick=${() => toggle(key)}>
                  <span class="hd-l"><i class="dot ${run ? 'running pulse' : fail ? 'failed' : 'done'}"></i><b>${run ? 'Working…' : 'Worked'}</b><span class="micro mono">${g.steps.length} step${g.steps.length === 1 ? '' : 's'} · ${dur(g.steps[0].ts, run ? Date.now() / 1e3 : end)}${fail ? ' · ' + fail + ' err' : ''}</span></span>
                  <span class="micro">${op ? 'Hide ▴' : 'Details ▾'}</span>
                </div>
                ${op ? g.steps.map((x, i) => {
                  const sk = key + '.' + i, so = !!openMap[sk];
                  const dcls = !x.done ? 'running pulse' : x.err ? 'failed' : 'done';
                  return html`<div class="st" key=${sk}>
                    <div class="sh" onClick=${() => toggle(sk)}>
                      <i class="dot ${dcls}"></i>
                      <span class="c"><b>${x.name}</b> ${x.cmd.split('\n')[0].slice(0, 90)}</span>
                      <span class="micro mono">${ago(x.ts)}</span>
                    </div>
                    ${so ? html`<div class="lbl">Command</div><pre>${x.cmd}</pre><div class="lbl">${x.done ? 'Output' : 'Running…'}</div>${x.done ? html`<pre>${x.out || '(no output)'}</pre>` : null}` : null}
                  </div>`;
                }) : null}
              </div>`;
            }
            const me = m.from === 'user', kind = m.kind || 'msg';
            const text = m.text || '';
            const key = Math.round(m.ts * 10) + '|' + m.from;
            if (kind === 'digest_offer') {
              let did = 'schlag2021', prompt = text, url = '';
              try {
                const j = JSON.parse(text);
                if (j && typeof j === 'object') {
                  did = j.digest_id || j.id || did;
                  prompt = j.prompt || j.title || prompt;
                  url = j.url || `/learn/#digest=${encodeURIComponent(did)}`;
                }
              } catch (e) {
                const tm = text.match(/\[\[DIGEST:([A-Za-z0-9_-]+)\|([^\]]+)\]\]/);
                if (tm) { did = tm[1]; prompt = `Want the digest of ${tm[2]}?`; }
                url = `/learn/#digest=${encodeURIComponent(did)}`;
              }
              if (!url) url = `/learn/#digest=${encodeURIComponent(did)}`;
              return html`<div class="run-note batch" key=${key}>
                <span class="run-note-tx"><b style="color:var(--acc)">Paper digest:</b> ${prompt}</span>
                <a class="btn-acc" style="min-height:40px;padding:6px 14px;text-decoration:none" href=${url}>Open digest →</a>
              </div>`;
            }
            if (kind === 'learn') {
              let lid = 'leaky-neuron', ltitle = text, lmin = '4', lwhy = 'While the run trains';
              try {
                const j = JSON.parse(text);
                if (j && typeof j === 'object') {
                  lid = j.id || lid; ltitle = j.title || ltitle; lmin = String(j.minutes || lmin); lwhy = j.why || lwhy;
                }
              } catch (e) {
                const parts = text.split('|').map(x => x.trim());
                if (parts.length >= 2) { lid = parts[0]; ltitle = parts[1]; lmin = (parts[2] || '4').replace(/\s*min.*/i, ''); lwhy = parts[3] || lwhy; }
              }
              return html`<div class="run-note batch" key=${key}>
                <span class="run-note-tx">
                  <b style="color:var(--acc)">${lwhy}:</b> ${ltitle} <span class="micro mono">(${lmin} min)</span>
                </span>
                <a class="btn-acc" style="min-height:40px;padding:6px 14px;text-decoration:none" href=${`/learn/#${encodeURIComponent(lid)}`}>Open →</a>
              </div>`;
            }
            if (m.from === 'runs') {
              const bm = text.match(/BATCH DONE\s+([A-Za-z0-9._-]+)/i);
              const isBatch = !!bm;
              const batchId = bm ? bm[1] : '';
              return html`<div class="run-note ${isBatch ? 'batch' : ''}" key=${key}>
                <span class="run-note-tx">${isBatch ? html`<b style="color:var(--acc)">★ </b>` : ''}${text}</span>
                <span style="display:inline-flex;align-items:center;gap:8px;flex-shrink:0">
                  <span class="micro mono">${hhmm(m.ts)}</span>
                  ${isBatch && onDebrief ? html`<button type="button" class="btn-acc" style="min-height:36px;padding:4px 12px" onClick=${() => onDebrief(batchId)}>Debrief me</button>` : null}
                </span>
              </div>`;
            }
            const isLong = text.length > 450 || text.split('\n').length > 9;
            const op = !!openMap[key];
            const inlineDigests = [...text.matchAll(/\[\[DIGEST:([A-Za-z0-9_-]+)\|([^\]]+)\]\]/g)];
            const cleanText = inlineDigests.length ? text.replace(/\[\[DIGEST:([A-Za-z0-9_-]+)\|([^\]]+)\]\]/g, '').trim() : text;
            return html`<div class="chat ${me ? 'chat-end' : 'chat-start'}" key=${key}>
              <div class="chat-header">
                <span class="who" style="color:${me ? 'var(--acc)' : col(m.from)}">${m.from}</span>
                <span class="micro">→ ${m.to}</span>
                <time>${hhmm(m.ts)} · ${ago(m.ts)}</time>
              </div>
              <div class="chat-bubble ${kind}">
                <div class="md ${isLong && !op ? 'clip' : ''}" dangerouslySetInnerHTML=${{ __html: renderMd(cleanText) }}></div>
                ${inlineDigests.length ? html`<div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:8px">
                  ${inlineDigests.map(dm => html`<a class="btn-acc" style="min-height:40px;padding:6px 14px;text-decoration:none" href=${`/learn/#digest=${encodeURIComponent(dm[1])}`}>Digest: ${dm[2]} →</a>`)}
                </div>` : null}
                ${isLong ? html`<button class="more" type="button" onClick=${() => toggle(key)}>${op ? 'Show less ▴' : 'Show more ▾'}</button>` : null}
              </div>
            </div>`;
          }) : html`<div class="empty-note">No messages match this filter.</div>`}

          ${isWorking ? html`<div class="chat chat-start">
            <div class="chat-header"><span class="who" style="color:${col('lead')}">lead</span><time>working</time></div>
            <div class="chat-bubble"><div class="typing"><i></i><i></i><i></i></div></div>
          </div>` : null}
          <div id="end"></div>
        </div>

        ${hasNew ? html`<div class="new-msgs-wrap">
          <button type="button" id="new-msgs-pill" class="new-msgs-pill" onClick=${() => jumpToBottom(true)}>
            <${Icon} name="arrow-down" size=${15} /> New messages
          </button>
        </div>` : null}
      </div>

      <aside class="mini-village-aside" id="mv-desktop-slot">
        <${MiniVillage} S=${S} feed=${feed} filt=${filt} onSelectAgent=${setFilt} onExpandLive=${onExpandLive} />
      </aside>
    </div>
  `;
}

/* ---------- Agents & Terminal Peek View ---------- */
function AgentsView({ S }) {
  const [peekAddr, setPeekAddr] = useState(null);
  const [peekText, setPeekText] = useState('');
  const A = S.agents || {};
  const T = Array.isArray(S.terminals) ? S.terminals : [];

  async function loadPeek(addr) {
    setPeekAddr(addr);
    const r = await fetch('/api/peek?a=' + encodeURIComponent(addr));
    const d = await r.json();
    setPeekText(d.text || '');
  }

  return html`
    <div id="agents-body">
      <div class="grid" style="margin-bottom:16px">
        ${Object.entries(A).map(([n, a]) => {
          const c = a.status === 'working' ? 'running pulse' : a.status === 'done' ? 'done' : a.status === 'idle' ? 'queued' : 'failed';
          const meta = roleFor(n, a.role);
          return html`<div class="card agent-card">
            <div class="row">
              <span class="card-title"><img class="px" src=${meta.sprite} width="20" height="20" alt="" /><i class="dot ${c}"></i>${n}</span>
              <span class="micro mono">${a.status} · ${ago(a.updated)}</span>
            </div>
            ${a.role ? html`<div class="agent-role">${a.role}</div>` : null}
            <div class="agent-task">${(a.task || 'No active task').slice(0, 180)}</div>
          </div>`;
        })}
      </div>
      <div class="card">
        <h2><span>Terminals on this machine</span><span class="micro mono">${T.length}</span></h2>
        ${T.length ? T.map(t => html`<div class="term-row" onClick=${() => loadPeek(t.address)}>
          <span style="display:flex;align-items:center;gap:10px;min-width:0">
            <span class="term-addr">${t.address}</span>
            <b style="font-size:13.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${t.name || t.agent || 'terminal'}</b>
          </span>
          <span class="micro mono">${t.status || ''}</span>
        </div>`) : html`<div class="empty-note">No terminals found</div>`}
      </div>
    </div>
    <div id="peekbox">
      ${peekAddr ? html`<div class="card" style="margin-top:12px">
        <h2>
          <span class="mono">${peekAddr} · read-only</span>
          <span style="display:flex;gap:6px">
            <button class="btn-ghost" type="button" onClick=${() => loadPeek(peekAddr)}>Refresh</button>
            <button class="btn-ghost" type="button" onClick=${() => setPeekAddr(null)}>Close</button>
          </span>
        </h2>
        <pre>${peekText}</pre>
      </div>` : null}
    </div>
  `;
}

/* ---------- Toast Item (30s auto-dismiss with hover/touch pause; BATCH DONE persistent until dismissed) ---------- */
function ToastItem({ t, onDismiss, onDebrief }) {
  const remRef = useRef(30000);
  const startRef = useRef(0);
  const timerRef = useRef(null);
  const pausedRef = useRef(false);

  useEffect(() => {
    if (t.isBatch) return; // BATCH DONE stays until explicitly dismissed
    const startTimer = () => {
      clearTimeout(timerRef.current);
      startRef.current = Date.now();
      timerRef.current = setTimeout(() => onDismiss(t.id), Math.max(500, remRef.current));
    };
    startTimer();
    return () => clearTimeout(timerRef.current);
  }, [t.id, t.isBatch]);

  const pause = () => {
    if (t.isBatch || pausedRef.current) return;
    pausedRef.current = true;
    clearTimeout(timerRef.current);
    remRef.current = Math.max(1000, remRef.current - (Date.now() - startRef.current));
  };
  const resume = () => {
    if (t.isBatch || !pausedRef.current) return;
    pausedRef.current = false;
    startRef.current = Date.now();
    clearTimeout(timerRef.current);
    timerRef.current = setTimeout(() => onDismiss(t.id), Math.max(1000, remRef.current));
  };

  return html`<div class="toast ${t.isBatch ? 'batch' : ''}"
    onMouseEnter=${pause} onMouseLeave=${resume}
    onTouchStart=${pause} onTouchEnd=${resume}>
    <div class="toast-top">
      <div style="flex:1;min-width:0;word-break:break-word">
        <div class="row" style="margin-bottom:4px">
          <b style="color:${t.isBatch ? 'var(--acc)' : 'var(--ok)'}">${t.isBatch ? `Batch done${t.batchId ? ' · ' + t.batchId : ''}` : 'Run finished'}</b>
          <span class="micro mono">${hhmm(t.ts)}</span>
        </div>
        <div>${t.text}</div>
      </div>
      <button type="button" class="btn-ghost" style="min-height:36px;padding:4px 10px" aria-label="Dismiss" onClick=${() => onDismiss(t.id)}>×</button>
    </div>
    ${t.isBatch ? html`<div class="toast-acts">
      <button type="button" class="btn-acc" onClick=${() => onDebrief(t.batchId, t.id)}>Debrief me</button>
    </div>` : null}
  </div>`;
}

/* ---------- Toast Stack for Finished Runs (max 3) ---------- */
function ToastStack({ toasts, onDismiss, onDebrief }) {
  if (!toasts.length) return null;
  return html`<div class="toast-stack" id="toast-stack" aria-live="polite">
    ${toasts.map(t => html`<${ToastItem} key=${t.id} t=${t} onDismiss=${onDismiss} onDebrief=${onDebrief} />`)}
  </div>`;
}

/* ---------- Bell History Panel (last 30 run notifications) ---------- */
function BellPanel({ items, onClose, onDebrief }) {
  useEffect(() => {
    const onKey = e => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  return html`<div class="bell-panel" id="bell-panel" role="dialog" aria-label="Run notifications history">
    <div class="bell-hd">
      <span class="card-title"><${Icon} name="bell" size=${16} /> Run notifications <span class="micro mono">(${items.length})</span></span>
      <button type="button" class="btn-ghost" onClick=${onClose}>Close</button>
    </div>
    <div class="bell-list">
      ${items.length ? items.map(it => html`<div class="bell-item ${it.isBatch ? 'batch' : ''}" key=${it.id}>
        <div class="row">
          <b style="color:${it.isBatch ? 'var(--acc)' : 'var(--ok)'}">${it.isBatch ? `Batch done${it.batchId ? ' · ' + it.batchId : ''}` : 'Run finished'}</b>
          <span class="micro mono">${hhmm(it.ts)} · ${ago(it.ts)}</span>
        </div>
        <div style="word-break:break-word">${it.text}</div>
        ${it.isBatch ? html`<div class="toast-acts">
          <button type="button" class="btn-acc" onClick=${() => { onDebrief(it.batchId, it.id); onClose(); }}>Debrief me</button>
        </div>` : null}
      </div>`) : html`<div class="empty-note" style="padding:12px 4px">No run notifications recorded yet.</div>`}
    </div>
  </div>`;
}

/* ---------- Root App ---------- */
function _readSess(k, fallback) {
  try { return sessionStorage.getItem(k) ?? fallback; } catch (e) { return fallback; }
}
function _writeSess(k, v) {
  try { if (v) sessionStorage.setItem(k, v); else sessionStorage.removeItem(k); } catch (e) {}
}

function App() {
  const [S, setS] = useState(null);
  const [feed, setFeed] = useState(null);
  const [proj, setProjState] = useState(() => { try { return localStorage.getItem('herdr-proj') || 'main'; } catch (e) { return 'main'; } });
  const [projects, setProjects] = useState([{ id: 'main', title: 'main', dash: true }]);
  const [drawer, setDrawer] = useState(false);
  window.PROJECT = proj;
  const isDash = proj === 'main';
  const [tab, setTab] = useState(() => (((typeof window !== 'undefined') && (window.PROJECT || 'main') === 'main') ? 'village' : 'chat'));
  function pickProject(id) {
    window.PROJECT = id; try { localStorage.setItem('herdr-proj', id); } catch (e) {}
    setProjState(id); setS(null); setFeed(null); setTab(id === 'main' ? 'village' : 'chat'); setDrawer(false);
  }
  async function addProject() {
    const name = window.prompt('New project name (letters, digits, - _):');
    if (!name) return;
    const folder = window.prompt('Working folder on the server (optional, e.g. ~/projects/myproject):', '') || '';
    try {
      const r = await fetch('/api/newproject', { method: 'POST', body: JSON.stringify({ name, folder }) });
      const d = await r.json();
      if (d.error) { window.alert('Could not create: ' + d.error); return; }
      await loadProjects(); pickProject(d.id);
    } catch (e) { window.alert('Could not create the project'); }
  }
  async function loadProjects() {
    try { const r = await fetch('/api/projects'); if (r.ok) setProjects(await r.json()); } catch (e) {}
  }
  const [liveExpanded, setLiveExpanded] = useState(false);
  const [draft, setDraftState] = useState(() => _readSess('draft', ''));
  const [draftTo, setDraftToState] = useState(() => _readSess('draft_to', 'lead'));
  const [locked, setLocked] = useState(false);
  const [netErr, setNetErr] = useState(false);
  const [sendNonce, setSendNonce] = useState(0);
  const [toasts, setToasts] = useState([]);
  const [bellOpen, setBellOpen] = useState(false);
  const [runHistory, setRunHistory] = useState([]);
  const [unreadRuns, setUnreadRuns] = useState(0);
  const [quotaHistory, setQuotaHistory] = useState({ ts: [], gemWk: [], gem5h: [], claWk: [] });
  const pageLoadTsRef = useRef(Date.now() / 1e3);
  const seenRunKeysRef = useRef(new Set());
  const bellOpenRef = useRef(false);

  const setDraft = v => { setDraftState(v); _writeSess('draft', v); };
  const setDraftTo = v => { setDraftToState(v); _writeSess('draft_to', v); };
  const dismissToast = id => setToasts(prev => prev.filter(t => t.id !== id));
  const toggleBell = () => {
    setBellOpen(prev => {
      const next = !prev;
      bellOpenRef.current = next;
      if (next) setUnreadRuns(0);
      return next;
    });
  };
  const closeBell = () => { bellOpenRef.current = false; setBellOpen(false); };

  async function triggerDebrief(batchId, toastId) {
    const msg = 'debrief ' + (batchId || 'latest');
    try {
      await fetch('/api/post', { method: 'POST', body: JSON.stringify({ to: 'lead', text: msg, project: window.PROJECT || 'main' }) });
      if (toastId) dismissToast(toastId);
      setTab('chat');
      await Promise.all([load(), loadFeed()]);
      setSendNonce(n => n + 1);
    } catch (e) {}
  }

  useEffect(() => {
    document.body.className = (tab === 'chat' && !liveExpanded) ? 'has-compose chat-split' : '';
  }, [tab, liveExpanded]);

  async function loadFeed() {
    try {
      const pj = window.PROJECT || 'main';
      const r = await fetch('/api/feed?p=' + encodeURIComponent(pj));
      if (r.ok) { const fd = await r.json(); if ((window.PROJECT || 'main') === pj) setFeed(fd); }
    } catch (e) {}
  }

  async function load() {
    try {
      const pj = window.PROJECT || 'main';
      const r = await fetch('/api/state?p=' + encodeURIComponent(pj));
      if (r.status === 401) { setLocked(true); return; }
      const d = await r.json();
      if ((window.PROJECT || 'main') !== pj) return;
      setS(d);
      setNetErr(false);

      // Build last 30 run notifications history + detect NEW messages after page load
      const allRuns = [];
      const freshRunToasts = [];
      for (const m of (d.chat || [])) {
        if (m.from !== 'runs' || !m.ts) continue;
        const txt = String(m.text || '').trim();
        const key = `${m.ts}|${txt.slice(0, 60)}`;
        const bm = txt.match(/BATCH DONE\s+([A-Za-z0-9._-]+)/i);
        const item = { id: key, text: txt, ts: m.ts, isBatch: !!bm, batchId: bm ? bm[1] : '' };
        allRuns.push(item);
        if (m.ts <= pageLoadTsRef.current || seenRunKeysRef.current.has(key)) continue;
        seenRunKeysRef.current.add(key);
        freshRunToasts.push(item);
        if (typeof Notification !== 'undefined' && Notification.permission === 'granted') {
          try { new Notification(item.isBatch ? `Batch done: ${item.batchId}` : 'Run finished', { body: txt }); } catch (e) {}
        }
      }
      setRunHistory(allRuns.slice(-30).reverse());
      if (freshRunToasts.length) {
        if (!bellOpenRef.current) setUnreadRuns(n => n + freshRunToasts.length);
        setToasts(prev => {
          const next = [...prev, ...freshRunToasts];
          while (next.length > 3) {
            const idx = next.findIndex(x => !x.isBatch);
            next.splice(idx >= 0 ? idx : 0, 1);
          }
          return next;
        });
      }

      const q = (d.status || {}).quota || [];
      const findQ = re => { const x = q.find(item => re.test(item.label)); return x ? Number(x.used) || 0 : 0; };
      setQuotaHistory(prev => {
        const now = Math.floor(d.now || Date.now() / 1e3);
        if (prev.ts.length && prev.ts[prev.ts.length - 1] === now) return prev;
        const cap = arr => arr.length >= 60 ? arr.slice(-59) : arr;
        return {
          ts: [...cap(prev.ts), now],
          gemWk: [...cap(prev.gemWk), findQ(/gemini.*weekly/i)],
          gem5h: [...cap(prev.gem5h), findQ(/gemini.*five/i)],
          claWk: [...cap(prev.claWk), findQ(/claude.*weekly/i)],
        };
      });
    } catch (e) {
      setNetErr(true);
    }
  }

  useEffect(() => { load(); loadFeed(); loadProjects(); }, [proj]);
  useEffect(() => {
    loadProjects();
    const pid = setInterval(loadProjects, 15000);
    const id = setInterval(load, 5000);
    const fid = setInterval(loadFeed, 2500);
    return () => { clearInterval(id); clearInterval(fid); clearInterval(pid); };
  }, []);

  if (locked) {
    return html`<div class="card" style="max-width:440px;margin:48px auto">
      <h3 style="margin:0 0 8px">Locked</h3>
      <p class="sub" style="margin:0">Open the link with <code class="mono">?k=TOKEN</code> once to authenticate.</p>
    </div>`;
  }
  if (!S) return html`<div class="sub" style="padding:32px;text-align:center">Connecting to Herdr…</div>`;

  const age = (S.now || 0) - ((S.jobs || {}).updated || 0);
  const ageMin = Math.round(age / 60);
  const stale = (S.jobs || {}).updated && age > 300;
  const working = S.lead === 'working';
  const tc = (S.truth || {}).clusters || {};
  const L = S.lstat || {}, R = L.runs || [];

  const navItems = [
    { id: 'village', label: 'Village',       icon: 'home' },
    { id: 'jobs',    label: 'Jobs',          icon: 'server' },
    { id: 'chat',    label: 'Chat',          icon: 'message-square' },
    { id: 'quota',   label: 'Quota & links', icon: 'gauge' },
    { id: 'agents',  label: 'Agents',        icon: 'cpu' },
  ];

  return html`
    <header>
      <div class="hdr-in">
        <div class="hdr-top">
          <div class="brand">
            <button type="button" class="proj-btn" onClick=${() => { setDrawer(true); loadProjects(); }} aria-label="Projects">
              <span class="brand-mark"><${Icon} name="activity" size=${15} /></span>
              <h1>Herdr</h1><span class="proj-name">${((projects.find(x => x.id === proj) || {}).title) || proj}</span><span class="proj-caret">&#9662;</span>
            </button>
          </div>
          <div class="hdr-meta">
            ${netErr ? html`<span class="warn-pill err" id="warn-pill">offline</span>`
              : stale ? html`<span class="warn-pill" id="warn-pill">jobs stale ${ageMin}m</span>` : null}
              <${Icon} name="graduation-cap" size=${17} /><span>Learn</span>
            </a>
            <button type="button" id="btn-bell" class="bell-btn ${bellOpen ? 'on' : ''}" aria-label="Run notifications" onClick=${toggleBell}>
              <${Icon} name="bell" size=${17} />
              ${unreadRuns > 0 ? html`<span class="bell-badge" id="bell-badge">${unreadRuns}</span>` : null}
            </button>
            <span class="age-tag" id="age">sync ${ago((S.jobs || {}).updated)}</span>
          </div>
        </div>
        <div class="pills" id="pills">
          <span class="pill" onClick=${() => setTab('village')}><i class="dot ${working ? 'running pulse' : 'done'}"></i>lead <span class="cnt">${working ? 'working' : 'idle'}</span></span>
          ${Object.entries(tc).map(([n, c]) => {
            const r = c.error ? -1 : (c.runs || []).filter(j => j.state === 'running').length;
            const d = r > 0 ? 'running' : r < 0 ? 'failed' : 'queued';
            return html`<span class="pill" onClick=${() => setTab('jobs')}><i class="dot ${d}"></i>${n} <span class="cnt">${r < 0 ? '—' : r}</span></span>`;
          })}
        </div>
      </div>
      <div class="sbar-wrap">
        <div class="sbar" id="sbar" onClick=${() => setTab('jobs')}>
          ${L.state === 'working' ? html`
            <div class="l1">
              <span class="l1-left"><i class="dot running pulse"></i><b>Lead working</b><span class="micro mono">${dm(S.now - (L.turn_start || S.now))}</span></span>
              <span class="micro mono">${(L.doing || {}).name || ''} · ${dm(S.now - ((L.doing || {}).since || S.now))}</span>
            </div>
            ${(L.doing || {}).text ? html`<div class="l2 mono">${L.doing.text}</div>` : null}
          ` : html`
            <div class="l1">
              <span class="l1-left"><i class="dot ${R.length ? 'queued' : 'done'}"></i><b>Idle</b><span class="sub">· ${R.length ? `${R.length} active run${R.length > 1 ? 's' : ''}` : 'no active runs'}</span></span>
              <span class="micro mono">${dm(S.now - (L.last_event || S.now))} ago</span>
            </div>
          `}
          ${R.length ? html`<div class="sbar-runs">
            ${R.slice(0, 3).map(r => {
              const hasTot = r.total && r.step != null;
              const p = hasTot ? Math.min(100, Math.round(100 * r.step / r.total)) : 0;
              return html`<div class="sbar-run">
                <div class="sbar-run-top">
                  <span class="sbar-run-id">${r.id}</span>
                  <span class="mono">${hasTot ? p + '%' : 'init'}${r.bpc ? ' · ' + r.bpc : ''}${r.eta_s ? ' · ' + dm(r.eta_s) : ''}</span>
                </div>
                <div class="mini"><i style="width:${p}%"></i></div>
              </div>`;
            })}
          </div>` : null}
        </div>
      </div>
    </header>

    <main>
      ${tab === 'village' ? html`<${VillageView} S=${S} onJumpTab=${setTab} />` : null}
      ${tab === 'jobs'    ? html`<${JobsView} S=${S} />` : null}
      ${tab === 'chat'    ? html`<${ChatView} S=${S} feed=${feed} onExpandLive=${() => setLiveExpanded(true)} onDebrief=${bid => triggerDebrief(bid, null)} sendNonce=${sendNonce} />` : null}
      ${tab === 'quota'   ? html`<${QuotaView} S=${S} quotaHistory=${quotaHistory} stale=${stale} netErr=${netErr} ageMin=${ageMin} />` : null}
      ${tab === 'agents'  ? html`<${AgentsView} S=${S} />` : null}
    </main>

    ${drawer ? html`<div class="proj-scrim" onClick=${() => setDrawer(false)}><div class="proj-drawer" onClick=${e => e.stopPropagation()}>
      <div class="proj-hd">Projects</div>
      <button type="button" class="proj-add" onClick=${addProject}>+ New project</button>
      ${projects.map(x => html`<button type="button" class="proj-item ${x.id === proj ? 'on' : ''}" onClick=${() => pickProject(x.id)}>
        <b>${x.title}</b><span>${x.agents != null ? x.agents + ' agents' : ''}${x.folder ? ' · ' + x.folder.replace(/^.*\//, '') : ''}</span></button>`)}
    </div></div>` : null}

    ${bellOpen ? html`<${BellPanel} items=${runHistory} onClose=${closeBell} onDebrief=${triggerDebrief} />` : null}

    <${ToastStack} toasts=${toasts} onDismiss=${dismissToast} onDebrief=${triggerDebrief} />

    ${liveExpanded ? html`<${LiveOverlay} feed=${feed} agents=${S.agents} onClose=${() => setLiveExpanded(false)} />` : null}

    ${(tab === 'chat' && !liveExpanded) ? html`<${ComposeBar} agents=${S.agents} to=${draftTo} setTo=${setDraftTo} onSent=${async () => { await Promise.all([load(), loadFeed()]); setSendNonce(n => n + 1); }} />` : null}

    <nav aria-label="Primary navigation">
      ${navItems.filter(item => isDash || item.id === 'chat' || item.id === 'agents').map(item => html`<button type="button" data-t=${item.id} class=${tab === item.id ? 'on' : ''} onClick=${() => setTab(item.id)}>
        <${Icon} name=${item.icon} size=${18} />
        <span>${item.label}</span>
      </button>`)}
    </nav>
  `;
}

render(html`<${App} />`, document.getElementById('app'));
</script>
</body>
</html>"""

if __name__ == "__main__":
    srv = ThreadingHTTPServer((BIND, PORT), H)
    print(f"Web UI on http://{BIND}:{PORT}/?k={TOKEN}", flush=True)
    srv.serve_forever()
