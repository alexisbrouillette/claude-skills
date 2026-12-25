#!/usr/bin/env python3
"""Token/time cap for sub-agents (pi + OpenCode).

Measure context size per agent in spawn_registry.jsonl, log to token_cap.log.
With --enforce: agents at >=CAP_TOKENS get /compact via hc send (cooldown; killed and
respawned via spawn_auto.py only if context does not drop within 120 s); agents at
>=60 min are killed and respawned; agents at >=HARD_STOP_TOKENS are killed, not respawned.
Names in token_cap_exempt.txt are never touched.

Usage: python3 token_cap.py [--enforce] [--loop SECONDS]
"""
import re
import argparse, glob, json, os, sqlite3, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
PI_SESSIONS = os.path.expanduser("~/.pi/agent/sessions")
AGY_BRAIN = os.path.expanduser("~/.gemini/antigravity-cli/brain")
OC_DB = os.path.expanduser("~/.local/share/opencode/opencode.db")
OC_LOGS = os.path.join(HERE, "logs")
REGISTRY = os.path.join(HERE, "spawn_registry.jsonl")
LOG = os.path.join(HERE, "token_cap.log")
EXEMPT = os.path.join(HERE, "token_cap_exempt.txt")
STATE = os.path.join(HERE, "token_cap_state.json")  # first-seen epoch per agent
CAP_TOKENS = 60000  # alexis: 60k cap for all agents
HARD_STOP_TOKENS = 200000
MAX_AGE_S = 3600
LEAD_COMPACT_COOLDOWN_S = 600
BURN_BRAKE_TOKENS = 250000  # per agent: brake only that agent at >=250k new tokens in BURN_BRAKE_WINDOW_S
BURN_BRAKE_WINDOW_S = 300
DAILY_STOP_TOKENS = 5_000_000  # alexis: 5M per provider per 24h
BURN_LOG = os.path.join(HERE, "quota_burn.jsonl")
PROVIDER_AGENTS = {"opencode-go": ("opencode",), "opencode": ("opencode",),
                   "agy": ("antigravity",), "copilot": ("pi",), "kilo": ("kilo",)}
PROV_ALIAS = {"agy": "antigravity"}  # one service -> one stop threshold
CHAT = os.path.expanduser("~/.claude/skills/agent-chat/scripts/chat.py")
HC = os.path.expanduser("~/.local/bin/hc")
PROGRESS_DIR = os.path.join(HERE, "sja", "progress")
SAVE_PROGRESS_TIMEOUT_S = 120
SAVE_PROGRESS_POLL_S = 10


def pi_tokens(path):
    """Context size from the last assistant usage in a pi session jsonl."""
    last = None
    with open(path, errors="replace") as f:
        for line in f:
            if '"usage"' not in line:
                continue
            try:
                u = json.loads(line).get("message", {}).get("usage")
            except (json.JSONDecodeError, AttributeError):
                continue
            if u:
                last = u
    if not last:
        return None
    return last.get("totalTokens") or (
        last.get("input", 0) + last.get("cacheRead", 0) + last.get("cacheWrite", 0))


def oc_tokens(path):
    """Context size from the last OpenCode step-finish event."""
    last = None
    with open(path, errors="replace") as f:
        for line in f:
            if "step_finish" not in line:
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            t = ev.get("part", {}).get("tokens", {}).get("total")
            if t is not None:
                last = t
    return last


def oc_lead_tokens(cwd):
    """Context size of the newest OpenCode lead session in cwd, from opencode.db."""
    if not os.path.exists(OC_DB):
        return None
    db = sqlite3.connect(f"file:{OC_DB}?mode=ro", uri=True, timeout=5)
    try:
        for sid, in db.execute(
                "select id from session where directory=? and parent_id is null "
                "order by time_updated desc limit 30", (os.path.normpath(cwd),)):
            first = db.execute("select data from part where session_id=? order by time_created limit 1", (sid,)).fetchone()
            if not first or "You are 'lead'" not in first[0]:
                continue
            row = db.execute(
                "select json_extract(data,'$.tokens.total') from message where session_id=? "
                "and json_extract(data,'$.role')='assistant' "
                "and json_extract(data,'$.tokens.total') is not null "
                "order by time_created desc limit 1", (sid,)).fetchone()
            return row[0] if row else None
    finally:
        db.close()
    return None


def agy_tokens(path):
    """Context size from the last PLANNER_RESPONSE in an agy transcript.jsonl."""
    last = None
    with open(path, errors="replace") as f:
        for line in f:
            if "PLANNER_RESPONSE" not in line:
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            inp = ev.get("input_tokens")
            cr = ev.get("cache_read_tokens", 0)
            if inp is not None:
                last = inp + cr
    return last


def find_agy_session(name, cwd):
    """Newest agy transcript.jsonl whose first 4 KB match name or cwd."""
    files = sorted(glob.glob(os.path.join(AGY_BRAIN, "*", ".system_generated", "logs", "transcript.jsonl")),
                   key=os.path.getmtime, reverse=True)
    needles = (f"'{name}' agent", f'"name":"{name}"') if name != "lead" else (cwd,)
    for p in files[:20]:
        with open(p, errors="replace") as f:
            head = f.read(4000)
            if any(n in head for n in needles):
                return p
    return files[0] if name == "lead" and files else None


def find_pi_session(name, cwd):
    """Newest pi session file (for this cwd) whose first 4 KB identify the agent name."""
    d = os.path.join(PI_SESSIONS, "--" + cwd.strip("/").replace("/", "-") + "--")
    files = sorted(glob.glob(os.path.join(d, "*.jsonl")), key=os.path.getmtime, reverse=True)
    needles = (f"'{name}' agent", f'"name":"{name}"', f'"name": "{name}"')
    for p in files[:20]:
        with open(p, errors="replace") as f:
            head = f.read(4000)
            if any(n in head for n in needles):
                return p
    return None


def load_exempt():
    if not os.path.exists(EXEMPT):
        return set()
    with open(EXEMPT) as f:
        return {l.strip() for l in f if l.strip() and not l.startswith("#")}


def load_registry(path=REGISTRY):
    """Latest registry record per agent name."""
    recs = {}
    with open(path) as f:
        for line in f:
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            argv = r.get("argv") or []
            if len(argv) >= 2:
                recs[argv[1]] = r
    return recs


def measure(recs):
    """Return [(name, tokens_or_None, session_path_or_None)] checking Pi, OpenCode, then agy logs."""
    rows = []
    for name, r in recs.items():
        cwd = r.get("cwd", HERE)
        p = find_pi_session(name, cwd)
        toks = pi_tokens(p) if p else None
        if AGENT_OF.get(name) == "antigravity":  # trust hc agent type over name prefix
            agy_p = find_agy_session(name, cwd)
            if agy_p:
                p, toks = agy_p, agy_tokens(agy_p)
        if toks is None:
            oc_p = os.path.join(OC_LOGS, f"oc_{name}.jsonl")
            if os.path.exists(oc_p):
                p = oc_p
                toks = oc_tokens(oc_p)
        if toks is None:
            agy_p = find_agy_session(name, cwd)
            if agy_p:
                p = agy_p
                toks = agy_tokens(agy_p)
        rows.append((name, toks, p))
    return rows


def decide(toks, age_s):
    """'hard_stop' | 'cap' | 'time' | None."""
    if toks is not None and toks <= 1:  # unreadable session: never kill on a 0/1 reading
        return None
    if toks is not None and toks >= HARD_STOP_TOKENS:
        return "hard_stop"
    if toks is not None and toks >= CAP_TOKENS:
        return "cap"
    if age_s >= MAX_AGE_S:
        return "time"
    return None


AGENT_OF = {}  # name -> real hc agent type (pi, opencode, antigravity, ...)


def hc_addresses():
    """Map agent name (with pi-/copilot- prefix stripped) -> hc terminal address."""
    try:
        out = subprocess.run([HC, "ls"], capture_output=True, text=True, timeout=20).stdout
        terms = json.loads(out).get("terminals", [])
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        log({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "name": "hc_addresses", "error": f"{type(e).__name__}: {e}"})
        return {}
    addr = {}
    for t in terms:
        n = t.get("name", "")
        for pre in ("pi-", "copilot-", "agy-"):
            if n.startswith(pre):
                n = n[len(pre):]
        addr[n] = t.get("address")
        AGENT_OF[n] = t.get("agent") or ""
    return addr


def resume_task(name, task_file, progress=None):
    """Write a resume task file pointing at the agent's saved progress or STATE file."""
    state = os.path.join(HERE, "tasks", f"{name}_STATE.md")
    src = progress if progress and os.path.exists(progress) else (state if os.path.exists(state) else task_file)
    path = os.path.join(HERE, "tasks", f"{name}_resume_{int(time.time())}.md")
    with open(path, "w") as f:
        f.write(f"# Resume {name}\nYour context was reset at the token/time cap.\n"
                f"Original task: {task_file}\nresume from {src}\n"
                "Read that file, continue the next unfinished step, and write a STATE line after each step.\n")
    return path


QUIET_ACTIONS = (None, "", "ok", "no_terminal_skip", "exempt", "already_stopped", "dry_run")


def log(rec):
    # 1218: only log events. The per-minute "ok"/skip rows made a 100 MB log per day.
    if rec.get("action") in QUIET_ACTIONS and not rec.get("error"):
        return
    try:
        if os.path.getsize(LOG) > 20 * 1024 * 1024:
            os.replace(LOG, LOG + ".1")
    except OSError:
        pass
    with open(LOG, "a") as lg:
        lg.write(json.dumps(rec) + "\n")
    print(json.dumps(rec))


def auto_progress(agent, session, path):
    """1218: an agent that is mid-turn never answers 'write progress' in time (5 of 5 timed out). Build the
    progress file ourselves from its session log: its last statements and last commands. Returns path or None."""
    try:
        if not session or not str(session).endswith(".jsonl") or not os.path.exists(session):
            return None
        texts, cmds = [], []
        with open(session, errors="replace") as f:
            for line in f:
                try:
                    m = json.loads(line).get("message") or {}
                except json.JSONDecodeError:
                    continue
                if m.get("role") != "assistant" or not isinstance(m.get("content"), list):
                    continue
                for c in m["content"]:
                    if c.get("type") == "text" and (c.get("text") or "").strip():
                        texts.append(c["text"].strip())
                    elif c.get("type") in ("toolCall", "tool_use"):
                        a = c.get("arguments") or c.get("input") or {}
                        cmds.append(f'{c.get("name")}: ' + str(a.get("command") or a.get("path") or a.get("file_path") or a)[:200])
        if not texts and not cmds:
            return None
        os.makedirs(PROGRESS_DIR, exist_ok=True)
        with open(path, "w") as f:
            f.write(f"# Progress of {agent} (auto-extracted at {time.strftime('%Y-%m-%d %H:%M')} when its context hit the cap)\n"
                    "The agent did not write this itself. Verify before relying on it; continue from the last statements below.\n\n"
                    "## Last statements\n" + "\n\n".join(t[:700] for t in texts[-6:]) +
                    "\n\n## Last actions\n" + "\n".join("- " + c for c in cmds[-15:]) + "\n")
        return path
    except (OSError, ValueError):
        return None


def save_progress(agent, session=None):
    """Ask agent to write its progress, wait <=120 s (poll 10 s). Returns path if saved, else None (logs WARNING)."""
    path = os.path.join(PROGRESS_DIR, f"{agent}.md")
    os.makedirs(PROGRESS_DIR, exist_ok=True)
    auto = auto_progress(agent, session, path)
    if auto:
        log({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "name": agent, "action": "progress_auto", "path": auto})
        return auto
    ts = time.time()
    ack, err = None, None
    try:
        subprocess.run(["python3", CHAT, "post", "snn", "--from", "token_cap", "--to", agent,
                        "--text", f"STOP: write progress to agy_lab/comm/sja/progress/{agent}.md now, then reply 'saved'"],
                       capture_output=True, timeout=20)
        log({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "name": agent, "action": "ask_save_progress", "path": path})
        deadline = ts + SAVE_PROGRESS_TIMEOUT_S
        while time.time() < deadline:
            if os.path.exists(path) and os.path.getsize(path) > 0:
                ack = "file"
                break
            out = subprocess.run(["python3", CHAT, "read", "snn", "--for", "token_cap", "--since", str(ts)],
                                 capture_output=True, text=True, timeout=20).stdout
            if "saved" in out.lower():
                ack = "reply"
                break
            time.sleep(SAVE_PROGRESS_POLL_S)
    except (OSError, subprocess.SubprocessError) as e:
        err = f"{type(e).__name__}: {e}"
    if ack:
        log({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "name": agent, "action": "progress_saved", "via": ack, "path": path})
        return path
    log({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "name": agent, "action": "progress_timeout", "warning": True,
         "reason": err or f"no progress file or 'saved' reply after {SAVE_PROGRESS_TIMEOUT_S}s"})
    return None


def enforce_one(name, toks, why, rec, addr, state_path_unused=None):
    """Kill (hc kill) and respawn (spawn_auto.py) one agent. Returns action string."""
    a = addr.get(name)
    if not a:
        return "no_terminal_skip"
    sess = None
    try:
        sess = measure({name: rec})[0][2]
    except Exception:
        pass
    progress = save_progress(name, sess) if why != "hard_stop" else None
    subprocess.run([HC, "kill", a], capture_output=True, timeout=30)
    if why == "hard_stop":
        return "killed_no_respawn"
    argv = list(rec.get("argv") or [])
    if "--task-file" in argv:
        i = argv.index("--task-file")
        argv[i + 1] = resume_task(name, argv[i + 1], progress)
    cmd = [sys.executable, os.path.join(HERE, "spawn_auto.py")] + argv
    subprocess.run(cmd, cwd=rec.get("cwd", HERE), capture_output=True, timeout=120)
    return "killed_respawned"


def wait_compacted(name, recs, timeout=None):
    """Poll the agent's context after /compact; True once it drops below CAP_TOKENS."""
    deadline = time.time() + (SAVE_PROGRESS_TIMEOUT_S if timeout is None else timeout)
    while time.time() < deadline:
        time.sleep(SAVE_PROGRESS_POLL_S)
        try:
            _, toks, _ = measure({name: recs[name]})[0]
        except (OSError, ValueError, sqlite3.Error):
            toks = None
        if toks is not None and toks < CAP_TOKENS:
            return True
    return False


def live_leads():
    """Return all live lead-* terminals from hc ls across all projects."""
    try:
        out = subprocess.run([HC, "ls"], capture_output=True, text=True, timeout=20).stdout
        terms = json.loads(out).get("terminals", [])
    except (OSError, ValueError, subprocess.SubprocessError):
        return []
    return [t for t in terms if t.get("name", "").startswith("lead-")]


def _snap_agent_totals(path=BURN_LOG):
    """(epoch_ts, {agent: tokens}) of the last two quota_burn snapshots with by_agent, oldest first."""
    snaps = []
    if not os.path.exists(path):
        return snaps
    with open(path, errors="replace") as f:
        for line in f:
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(d.get("by_agent"), dict):
                continue  # old snapshot without per-agent totals
            try:
                ts = time.mktime(time.strptime(d.get("ts", ""), "%Y-%m-%dT%H:%M:%S"))
            except ValueError:
                continue
            snaps.append((ts, {k: int(v) for k, v in d["by_agent"].items()}))
            del snaps[:-2]
    return snaps


def _brake_addr(name, addr):
    """hc address of an agent name (lead session names vary: lead, lead-wsl, lead-agy...)."""
    if name in addr:
        return addr[name]
    if name.startswith("lead"):
        return next((a for n, a in addr.items() if n.startswith("lead")), None)
    return None


def check_burn_brake(enforce, seen, now, addr, exempt, burn=BURN_LOG):
    """Per-agent brake on real usage (quota_burn by_agent deltas, not context sizes): an agent
    that burned >=BURN_BRAKE_TOKENS within BURN_BRAKE_WINDOW_S is killed alone; a lead is warned +
    compacted, never killed. No global PAUSED. Returns the set of agents over the limit."""
    snaps = _snap_agent_totals(burn)
    if len(snaps) < 2 or snaps[-1][0] - snaps[-2][0] > BURN_BRAKE_WINDOW_S:
        return set()  # no fresh 2-snapshot sample: never attribute hours of burn to one window
    prev, cur = snaps[-2][1], snaps[-1][1]
    hist = seen.get("_burn_hist")
    if not isinstance(hist, dict):  # old state format was one global list
        hist = {}
    hist = {k: [h for h in v if now - h[0] <= BURN_BRAKE_WINDOW_S] for k, v in hist.items()}
    for name, tot in cur.items():
        d = tot - prev.get(name, tot)  # new agent: no attribution, never brake on unknown burn
        if d > 0:
            hist.setdefault(name, []).append([now, d])
    seen["_burn_hist"] = {k: v for k, v in hist.items() if v}
    over = {n for n, v in hist.items() if v and sum(h[1] for h in v) >= BURN_BRAKE_TOKENS}
    # a terminal that already exited is not an agent any more: drop its history, never alert again
    for name in [n for n in over if not _brake_addr(n, addr)]:
        hist.pop(name, None)
    over = {n for n in over if n in hist}
    seen["_burn_hist"] = {k: v for k, v in hist.items() if v}
    if not over or not enforce:
        return over
    for k in [k for k in seen if k.startswith("_last_brake_") and now - seen[k] > BURN_BRAKE_WINDOW_S]:
        del seen[k]
    for name in sorted(over):
        a = _brake_addr(name, addr)
        lead = name.startswith("lead")
        key = "_lead_compact_" + a if lead else "_last_brake_" + name
        cooldown = LEAD_COMPACT_COOLDOWN_S if lead else BURN_BRAKE_WINDOW_S
        if now - seen.get(key, 0) < cooldown:
            continue  # already braked this window
        seen[key] = now
        if lead:
            subprocess.run([HC, "send", a, "/compact"], capture_output=True, timeout=20)
            action = "lead_compact"
        elif name in exempt:
            action = "exempt"
        else:
            subprocess.run([HC, "kill", a], capture_output=True, timeout=20)
            action = "killed"
        window = sum(h[1] for h in hist[name])
        log({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "name": name, "tokens": window,
             "action": action, "brake": "per_agent"})
        msg = (f"BURN BRAKE {name}: {window} tokens in <={BURN_BRAKE_WINDOW_S}s -> {action}."
               + (" Lead kept alive (compact)." if lead else " Others untouched."))
        for to in ("alexis", "lead"):
            subprocess.run(["python3", CHAT, "post", "snn", "--from", "token_cap", "--to", to,
                            "--kind", "alert", "--text", msg], capture_output=True, timeout=20)
    return over


def _sum_providers(by_model):
    """by_model -> {provider: tokens}, agy and antigravity in one bucket."""
    tot = {}
    for model, st in by_model.items():
        prov = model.split("/", 1)[0]
        prov = PROV_ALIAS.get(prov, prov)
        tot[prov] = tot.get(prov, 0) + int((st or {}).get("total") or 0)
    return tot


def provider_totals(path=BURN_LOG, now=None):
    """Newest quota_burn snapshot, by_model summed per provider prefix -> {provider: tokens}."""
    # shortcut: only the newest snapshot is used (it already covers a rolling 24 h); upgrade if snapshots get sparse
    if not os.path.exists(path):
        return {}
    now = now or time.time()
    last = None
    with open(path, errors="replace") as f:
        for line in f:
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(d.get("by_model"), dict):
                last = d
    if not last:
        return {}
    try:
        age = now - time.mktime(time.strptime(last.get("ts", ""), "%Y-%m-%dT%H:%M:%S"))
    except ValueError:
        age = 0.0
    if age > 86400:
        log({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "name": "_daily_stop", "action": "stale_skip", "age_h": round(age / 3600, 1)})
        return {}
    return _sum_providers(last["by_model"])


QUOTA_STOP_PCT = 95   # 1218: stop a provider when one of its quota windows is this full (replaces the 5M tokens/day count)
QUOTA_CLEAR_PCT = 85  # ...and lift the stop by itself once the window drops below this (resets)
QUOTA_LOG = os.path.join(HERE, "quota_log.jsonl")


def quota_pcts(path=QUOTA_LOG, now=None):
    """Newest quota_log.jsonl snapshot -> {provider: highest 'used %' over its 5-hour/weekly windows}. Providers
    without a percentage (opencode, kilo, free tiers) are not limited here. Stale (>30 min) snapshot -> {}."""
    try:
        with open(path, errors="replace") as f:
            last = json.loads(f.read().splitlines()[-1])
        age = (now or time.time()) - time.mktime(time.strptime(last["t"], "%Y-%m-%dT%H:%M:%S"))
        if age > 1800:
            return {}
    except (OSError, ValueError, KeyError, IndexError):
        return {}
    out = {}
    for k, v in (last.get("rows") or {}).items():
        if not isinstance(v, dict) or v.get("used") is None:
            continue
        w = k.split()[0]
        if w == "agy":
            prov = "antigravity"
        elif w == "claude":
            prov = "anthropic"
        elif w == "opencode-go":
            prov = "opencode-go"
        else:
            continue
        out[prov] = max(out.get(prov, 0.0), float(v["used"]))
    return out


def check_daily_stop(enforce, addr, exempt, burn=BURN_LOG, stop_dir=HERE, hc=HC, chat=CHAT, totals=None):
    """Quota stop (was: 5M tokens/day). A provider whose quota window is >= QUOTA_STOP_PCT gets
    DAILY_STOP.<provider>, its live agents are killed and alexis+lead are alerted. The stop lifts by itself
    when the window is back under QUOTA_CLEAR_PCT. Without enforce: only logs. Returns {provider: pct} over the limit."""
    pct = quota_pcts() if totals is None else totals
    for prov, v in pct.items():  # auto-clear
        f = os.path.join(stop_dir, "DAILY_STOP." + prov.replace("/", "-"))
        if os.path.exists(f) and v < QUOTA_CLEAR_PCT and enforce:
            os.remove(f)
            log({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "name": "_quota_stop_" + prov, "action": "cleared", "used_pct": v})
    tripped = {p: v for p, v in pct.items() if v >= QUOTA_STOP_PCT}
    for prov, t in tripped.items():
        stop = os.path.join(stop_dir, "DAILY_STOP." + prov.replace("/", "-"))
        exists = os.path.exists(stop)
        log({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "name": "_quota_stop_" + prov, "used_pct": t,
             "action": "warn" if not enforce else ("already_stopped" if exists else "stop")})
        if not enforce or exists:
            continue
        open(stop, "w").close()
        agents = PROVIDER_AGENTS.get(prov, (prov,))
        killed = []
        for nm, a in addr.items():
            if nm in exempt or nm.startswith("lead-"):
                continue
            if AGENT_OF.get(nm) in agents or nm == prov or nm.startswith((prov + "-", prov + "_")):
                subprocess.run([hc, "kill", a], capture_output=True, timeout=20)
                killed.append(nm)
        msg = (f"QUOTA STOP {prov}: a quota window is {t:.0f}% used (limit {QUOTA_STOP_PCT}%). "
               f"STOP file DAILY_STOP.{prov} set, killed {killed or 'none'}. It lifts by itself under {QUOTA_CLEAR_PCT}%.")
        for to in ("alexis", "lead"):
            subprocess.run(["python3", chat, "post", "snn", "--from", "token_cap", "--to", to,
                            "--kind", "alert", "--text", msg], capture_output=True, timeout=20)
    return tripped


def check_lead(enforce, seen, now):
    # 1218: the short-session loop lead never grows (fresh session per batch), nothing to compact
    try:
        if open(os.path.expanduser("~/.config/snn/lead-engine")).read().split()[0] == "loop":
            return {}
    except Exception:
        pass
    """Measure live lead(s) for this project and send /compact via hc send at >=CAP_TOKENS (never kills)."""
    totals = {}
    for t in live_leads():
        ag = t.get("agent") or ""
        addr = t.get("address")
        cwd = t.get("cwd", HERE)
        p = None
        try:
            if ag == "antigravity":
                p = find_agy_session("lead", cwd)
                toks = agy_tokens(p) if p else None
            elif ag in ("opencode", "snn-lead-opencode"):
                toks = oc_lead_tokens(cwd)
                p = f"opencode.db:{os.path.normpath(cwd)}"
            else:
                p = find_pi_session("lead", cwd)
                if not p:  # lead-wsl session header may not carry the name: use newest session for cwd
                    d = os.path.join(PI_SESSIONS, "--" + cwd.strip("/").replace("/", "-") + "--")
                    fs = glob.glob(os.path.join(d, "*.jsonl"))
                    p = max(fs, key=os.path.getmtime) if fs else None
                toks = pi_tokens(p) if p else None
        except (OSError, sqlite3.Error, ValueError) as e:
            log({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "name": t.get("name", "lead"),
                 "agent": ag, "error": f"{type(e).__name__}: {e}"})
            continue
        if toks is not None:
            totals[t.get("name", "lead")] = toks
        why = "cap" if (toks is not None and toks >= CAP_TOKENS) else None
        rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "name": t.get("name", "lead"),
               "tokens": toks, "age_min": 0.0, "why": why, "session": p}
        if why:
            last_c = seen.get("_lead_compact_" + addr, 0)
            if enforce and (now - last_c >= LEAD_COMPACT_COOLDOWN_S):
                subprocess.run([HC, "send", addr, "/compact"], capture_output=True, timeout=20)
                seen["_lead_compact_" + addr] = now
                rec["action"] = "compact_lead"
            else:
                rec["action"] = "cooldown" if enforce else "dry_run"
        log(rec)
    return totals


GROWTH_FILE = os.path.join(HERE, "token_growth.json")
GROWTH_WINDOW_S = 300          # compare with the value 5 min ago
GROWTH_JUMP_TOKENS = 40000     # grew this much in the window -> "exploding"
BIG_START_TOKENS = 25000       # an agent younger than 4 min that is already this big -> restart problem
ALERT_EVERY_S = 1800


def session_age_s(session, now):
    """Seconds since the session file's first event (header). None if unknown. Old sessions are never 'started big'."""
    try:
        with open(session, errors="replace") as f:
            d = json.loads(f.readline())
        ts = d.get("timestamp") or (d.get("message") or {}).get("timestamp")
        if isinstance(ts, (int, float)):
            return now - (ts / 1000 if ts > 1e11 else ts)
        import datetime
        return now - datetime.datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp()
    except (OSError, ValueError, TypeError):
        return None


def first_call_tokens(session):
    """Context size of the FIRST model call of a pi session (input + cache read + cache write), None if unknown.
    A child that does 8 tool calls in 90 s is at 30-50k tokens, but that is growth, not a big start: what tells a
    reloaded old session apart is the size of its first call (a fresh slim child starts at about 2.4k)."""
    try:
        with open(session, errors="replace") as f:
            for line in f:
                try:
                    u = (json.loads(line).get("message") or {}).get("usage")
                except ValueError:
                    continue
                if u:
                    t = u.get("input", 0) + u.get("cacheRead", 0) + u.get("cacheWrite", 0)
                    return t or None
    except (OSError, TypeError):
        pass
    return None


def growth_watch(totals, seen, now, enforce, sess_of=None, live=None):
    """1218: alert-only (never kills). Flags (a) sudden growth of an agent's context and (b) an agent that starts
    big, which means its restart reloaded an old session. The lead gets one chat alert per agent per 30 min."""
    try:
        hist = json.load(open(GROWTH_FILE)) if os.path.exists(GROWTH_FILE) else {}
    except (OSError, ValueError):
        hist = {}
    for name, toks in totals.items():
        if toks is None or name.startswith("_"):
            continue
        h = [x for x in hist.get(name, []) if now - x[0] <= 3600]
        age = now - seen.get(name, now)
        sage = session_age_s((sess_of or {}).get(name), now) if sess_of else None
        if sage is not None:
            age = min(age, sage) if sage < 0 else sage  # real age of the session, not of our bookkeeping
        why = None
        old = [x for x in h if now - x[0] >= GROWTH_WINDOW_S - 60]
        if old and toks - old[-1][1] >= GROWTH_JUMP_TOKENS:
            why = f"context grew {toks - old[-1][1]:,} tokens in {round((now - old[-1][0]) / 60)} min (now {toks:,})"
        elif not old and age < 240 and toks >= BIG_START_TOKENS and (live is None or name in live) and sage is not None \
                and (first_call_tokens((sess_of or {}).get(name)) or BIG_START_TOKENS) >= BIG_START_TOKENS:
            fc = first_call_tokens((sess_of or {}).get(name))
            why = f"started big: first call already {fc or toks:,} tokens ({round(age / 60, 1)} min after (re)start). Its restart probably reloaded an old session"
        h.append([now, toks])
        hist[name] = h
        last = hist.get("_alerted_" + name, [0])[0]
        if why and now - last >= ALERT_EVERY_S:
            hist["_alerted_" + name] = [now]
            log({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "name": name, "tokens": toks, "action": "growth_alert", "why": why})
            if enforce:
                subprocess.run(["python3", CHAT, "post", "snn", "--from", "token_cap", "--to", "lead", "--kind", "alert",
                                "--text", f"GROWTH ALERT {name}: {why}. Investigate (session file, restart path); no action taken."],
                               capture_output=True, timeout=20)
    for k in [k for k in hist if not k.startswith("_") and k not in totals and not hist[k]]:
        hist.pop(k)
    json.dump(hist, open(GROWTH_FILE, "w"))


IDLE_FILE = os.path.join(HERE, "token_idle.json")
IDLE_NUDGE_S = 480        # idle this long (terminal not working AND session file untouched) -> nudge the child
IDLE_ESCALATE_S = 1800    # still idle -> tell the lead it is stalled
MAX_TURNS = 80            # assistant turns; at this count the child is told to wrap up
MAX_TURNS_ALERT = 95      # still going -> tell the lead (no kill: the token cap already does that)
_PROVIDER_ERR = re.compile(r"429|rate.?limit|usage limit|quota|not supported|overloaded|unavailable|insufficient|ECONN|timed? ?out|auth", re.I)


def _session_tail(session):
    """-> (assistant_turns, last_stop_reason, last_error_text, last_statement) from a pi jsonl session."""
    turns, stop, err, last = 0, None, "", ""
    try:
        with open(session, errors="replace") as f:
            for line in f:
                try:
                    m = json.loads(line).get("message") or {}
                except json.JSONDecodeError:
                    continue
                if m.get("role") != "assistant":
                    continue
                turns += 1
                stop, err = m.get("stopReason"), (m.get("errorMessage") or "")
                if isinstance(m.get("content"), list):
                    for c in m["content"]:
                        if c.get("type") == "text" and (c.get("text") or "").strip():
                            last = c["text"].strip()
    except OSError:
        pass
    return turns, stop, err, last


def idle_watch(sess_of, exempt, now, enforce):
    """1218: signals for children, never kills. (a) FAILED: last turn ended in a provider error (429, model not
    supported...): the terminal just sits there. (b) FINISHED/IDLE: stopped without reporting -> nudge, then
    tell the lead. (c) TURN LIMIT: past MAX_TURNS turns -> wrap-up message, then alert."""
    try:
        st = json.load(open(IDLE_FILE)) if os.path.exists(IDLE_FILE) else {}
    except (OSError, ValueError):
        st = {}
    try:
        terms = {t["name"]: t for t in json.loads(subprocess.run([HC, "ls"], capture_output=True, text=True, timeout=20).stdout)["terminals"]}
    except Exception:
        return

    def say(to, name, text):
        if enforce:
            subprocess.run(["python3", CHAT, "post", "snn", "--from", "token_cap", "--to", to, "--kind", "alert",
                            "--text", text], capture_output=True, timeout=20)
        log({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "name": name, "action": "idle_signal", "to": to, "text": text[:200]})

    for name, sess in sess_of.items():
        t = terms.get(name)
        if not t or name in exempt or name.startswith("lead") or not sess or not str(sess).endswith(".jsonl") or not os.path.exists(sess):
            st.pop(name, None)
            continue
        s = st.setdefault(name, {})
        turns, stop, err, last = _session_tail(sess)
        quiet = now - os.path.getmtime(sess)
        working = (t.get("status") == "working")
        if working and quiet < 120:
            for k in ("nudged", "failed", "escalated"):  # alive again: re-arm the idle signals
                s.pop(k, None)
        if turns >= MAX_TURNS and not s.get("turn_warn") and quiet < 600:
            s["turn_warn"] = now
            if enforce:
                subprocess.run([HC, "send", "--force", t["address"], f"Turn limit reached ({turns} turns). Wrap up now: finish the current step, save your STATE, post your RESULT to the chat, and stop."], capture_output=True, timeout=20)
            log({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "name": name, "action": "turn_limit_wrapup", "turns": turns})
        elif turns >= MAX_TURNS_ALERT and s.get("turn_warn") and not s.get("turn_alert") and quiet < 600:
            s["turn_alert"] = now
            say("lead", name, f"TURN LIMIT {name}: {turns} turns, asked to wrap up at {MAX_TURNS} and still going. Check it.")
        if working or quiet < IDLE_NUDGE_S:
            continue
        # not working and the session has not moved for IDLE_NUDGE_S
        if stop == "error" or (err and _PROVIDER_ERR.search(err)):
            if not s.get("failed"):
                s["failed"] = now
                say("lead", name, f"FAILED {name}: stopped on a provider error after {turns} turns: {err[:160]}. It is waiting at its prompt; respawn it on another model.")
        elif not s.get("nudged"):
            s["nudged"] = now
            if enforce:
                subprocess.run([HC, "send", "--force", t["address"], "You stopped without reporting. If you are finished: post your RESULT to the chat and mark status done. If blocked: say exactly what blocks you. Otherwise continue the next step."], capture_output=True, timeout=20)
            log({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "name": name, "action": "idle_nudge", "idle_min": round(quiet / 60)})
        elif now - s["nudged"] >= IDLE_ESCALATE_S - IDLE_NUDGE_S and not s.get("escalated"):
            s["escalated"] = now
            say("lead", name, f"STALLED {name}: idle {round(quiet / 60)} min, did not react to a nudge. Last words: {last[:200]!r}. Read its result or respawn it.")
    for k in [k for k in st if k not in sess_of]:
        st.pop(k)
    json.dump(st, open(IDLE_FILE, "w"))


DEAD_FILE = os.path.join(HERE, "token_dead.json")
CHAT_FILE = os.path.expanduser("~/.cache/agent-chat/snn/chat.jsonl")
DEAD_GRACE_S = 180
DEAD_QUIET_S = 420
DEAD_WINDOW_S = 3 * 3600


def dead_children(recs, terms, chat_rows, now, exempt=(), sess_of=None):
    """1218: children whose terminal is gone but who never posted anything to the chat after being spawned
    (silent failure, e.g. a free model that does not exist). Returns [(name, age_min)]."""
    out = []
    for name, r in recs.items():
        ts = r.get("ts")
        if not ts or name in terms or name in exempt or name.startswith("lead"):
            continue
        try:
            t0 = time.mktime(time.strptime(ts, "%Y-%m-%dT%H:%M:%S"))
        except ValueError:
            continue
        age = now - t0
        if age < DEAD_GRACE_S or age > DEAD_WINDOW_S:
            continue
        # a child can be alive without an `hc ls` terminal (finished-but-hidden, or posting right at exit): only call it
        # dead when its session file has also been quiet for DEAD_QUIET_S
        sp = (sess_of or {}).get(name)
        try:
            quiet = now - os.path.getmtime(sp) if sp else None
        except OSError:
            quiet = None
        if quiet is None:
            if age < 900:
                continue
        elif quiet < DEAD_QUIET_S:
            continue
        if any(m.get("from") == name and m.get("ts", 0) >= t0 for m in chat_rows):
            continue
        out.append((name, round(age / 60)))
    return out


def dead_watch(recs, exempt, now, enforce, sess_of=None):
    try:
        terms = {t["name"] for t in json.loads(subprocess.run([HC, "ls"], capture_output=True, text=True, timeout=20).stdout)["terminals"]}
        rows = [json.loads(l) for l in open(CHAT_FILE) if l.strip()][-2000:]
    except Exception:
        return
    try:
        st = json.load(open(DEAD_FILE)) if os.path.exists(DEAD_FILE) else {}
    except (OSError, ValueError):
        st = {}
    for name, age in dead_children(recs, terms, rows, now, exempt, sess_of):
        key = name + "@" + str(recs[name].get("ts"))
        if key in st:
            continue
        st[key] = now
        text = (f"DIED {name}: its terminal is gone {age} min after spawn and it never posted anything to the chat. "
                f"Silent failure (model {recs[name].get('model', '?')} may not exist or crashed). Respawn it on another model.")
        if enforce:
            subprocess.run(["python3", CHAT, "post", "snn", "--from", "token_cap", "--to", "lead", "--kind", "alert", "--text", text],
                           capture_output=True, timeout=20)
        log({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "name": name, "action": "idle_signal", "to": "lead", "text": text[:200]})
    st = {k: v for k, v in st.items() if now - v < 3 * 86400}
    json.dump(st, open(DEAD_FILE, "w"))


# --- untracked long jobs: a local job running > 5 min that does not report progress is invisible in the web UI ---
UNTRACKED_FILE = os.path.join(HERE, "token_untracked.json")
UNTRACKED_AFTER_S = 300
_DAEMON_RE = re.compile(r"(--loop|http\.server|_srv\.py|/comm/(mem_watch|result_check|token_cap|quota_track|resource_watch|chat_notify|jobs_daemon|run_notify|truth|job_notify|watchdog)\b|/usr/|jupyter|snn_web)")
_JOB_RE = re.compile(r"(train|eval|sweep|probe|pilot|build|extract|dataset|experiment|bench|run_|_run|fit|gen_)", re.I)


def untracked_jobs(running, now, min_age=UNTRACKED_AFTER_S):
    """Pure: names of long-running local jobs with no progress reporting (no jobprog record, no pct)."""
    out = []
    for r in running:
        if r.get("source") != "pid" or r.get("tracked") or r.get("pct") is not None or r.get("total"):
            continue
        if (r.get("elapsed_s") or 0) < min_age:
            continue
        cmd = r.get("cmd") or ""
        if _DAEMON_RE.search(cmd):
            continue
        if not (r.get("log_path") or _JOB_RE.search(cmd)):
            continue
        out.append((r.get("name") or cmd[:40], r.get("pid"), int((r.get("elapsed_s") or 0) / 60), cmd[:100]))
    return out


def untracked_watch(now, enforce):
    try:
        sys.path.insert(0, HERE)
        import local_runs
        running = local_runs.collect_local_runs(max_age_s=3600, max_finished=0)["running"]
    except Exception:
        return
    try:
        st = json.load(open(UNTRACKED_FILE)) if os.path.exists(UNTRACKED_FILE) else {}
    except (OSError, ValueError):
        st = {}
    for name, pid, mins, cmd in untracked_jobs(running, now):
        key = f"{name}@{pid}"
        if key in st:
            continue
        st[key] = now
        text = (f"NO PROGRESS: local job {name} (pid {pid}) has run {mins} min and reports no progress, so alexis cannot see it in the web Runs tab. "
                f"Cmd: {cmd}. Add comm/jobprog.py reporting (Job(name,total).step(i,msg)/done()), or tell alexis why not.")
        if enforce:
            subprocess.run(["python3", CHAT, "post", "snn", "--from", "token_cap", "--to", "lead", "--kind", "alert", "--text", text],
                           capture_output=True, timeout=20)
        log({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "name": name, "action": "untracked_job", "to": "lead", "text": text[:200]})
    st = {k: v for k, v in st.items() if now - v < 3 * 86400}
    json.dump(st, open(UNTRACKED_FILE, "w"))


QUOTA_TRACK_EVERY_S = 540


def refresh_quota_log(now):
    """1218: nothing was running quota_track.py, so quota_log.jsonl went stale for a day and the quota stop was blind.
    Take a snapshot here whenever the newest one is older than QUOTA_TRACK_EVERY_S."""
    try:
        if now - os.path.getmtime(QUOTA_LOG) < QUOTA_TRACK_EVERY_S:
            return
    except OSError:
        pass
    subprocess.run(["python3", os.path.join(HERE, "quota_track.py"), "--once"], capture_output=True, timeout=150)


def run_once(enforce):
    now = time.time()
    refresh_quota_log(now)
    seen = json.load(open(STATE)) if os.path.exists(STATE) else {}
    recs = load_registry()
    exempt = load_exempt()
    addr = hc_addresses() if enforce else {}
    totals = {}
    sess_of = {}
    for name, toks, p in measure(recs):
        sess_of[name] = p
        if toks is not None and name not in exempt:
            totals[name] = toks
        seen.setdefault(name, now)
        age = now - seen[name]
        why = decide(toks, age)
        rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "name": name, "tokens": toks,
               "age_min": round(age / 60, 1), "why": why, "session": p}
        if why == "cap" and enforce and name not in exempt and name in addr and (not os.environ.get("TOKEN_CAP_DEBUG_PING") or name.endswith("_probe")):
            debug = bool(os.environ.get("TOKEN_CAP_DEBUG_PING"))
            key = "_worker_compact_" + name
            if not debug and now - seen.get(key, 0) < LEAD_COMPACT_COOLDOWN_S:
                rec["action"] = "cooldown"
            else:
                cmd = "[token_cap debug ping]" if debug else "/compact"
                r = subprocess.run([HC, "send", addr[name], cmd], capture_output=True, text=True, timeout=20)
                seen[key] = now
                if r.returncode != 0:
                    rec["action"] = f"compact_failed: {r.stderr.strip()[:200]}"
                elif debug or wait_compacted(name, recs):
                    rec["action"] = "compact_child"
                else:
                    # no 'compacted' signal in time: save progress, then kill/respawn as before
                    rec["action"] = "compact_timeout:" + enforce_one(name, toks, why, recs[name], addr)
                    seen.pop(name, None)
        elif why and enforce and name not in exempt:
            rec["action"] = enforce_one(name, toks, why, recs[name], addr)
            seen.pop(name, None)  # respawned agent starts a new clock
        elif why:
            rec["action"] = "exempt" if name in exempt else "dry_run"
        log(rec)
    totals.update(check_lead(enforce, seen, now))
    growth_watch(totals, seen, now, enforce, sess_of, addr)
    idle_watch(sess_of, exempt, now, enforce)
    dead_watch(recs, exempt, now, enforce, sess_of)
    untracked_watch(now, enforce)
    check_burn_brake(enforce, seen, now, addr, exempt)
    subprocess.run(['python3', os.path.join(HERE, 'quota_burn.py'), '--record'], capture_output=True, timeout=120)  # fresh 24 h snapshot, else stop uses stale data
    check_daily_stop(enforce, addr, exempt)
    with open(STATE, "w") as f:
        json.dump(seen, f)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--enforce", action="store_true")
    ap.add_argument("--loop", type=int, default=0, help="repeat every N seconds")
    a = ap.parse_args()
    while True:
        run_once(a.enforce)
        if not a.loop:
            break
        time.sleep(a.loop)


if __name__ == "__main__":
    main()
