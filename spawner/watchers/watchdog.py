#!/usr/bin/env python3
"""No-LLM watchdog (alexis: 'never again'): alerts alexis in the web chat when an agent idles/quiets, a run hangs, or nothing runs.
Loop every 120 s. Alerts deduped (cooldown 20 min per key). Stop with: kill $(cat /tmp/watchdog.pid)."""
import shlex, json, os, subprocess, time, glob, re
CHAT = os.path.expanduser("~/.claude/skills/agent-chat/scripts/chat.py")
AG = os.path.expanduser("~/.cache/agent-chat/snn/agents.json")
ROOT = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(ROOT, "watchdog.log"); last = {}
def sh(c): return subprocess.run(c, shell=True, capture_output=True, text=True, timeout=30).stdout
def alert(key, text, cool=14400):
    if time.time() - last.get(key, 0) < cool: return
    last[key] = time.time()
    open(LOG, "a").write(time.strftime("%H:%M ") + text + "\n")
    subprocess.run(["python3", CHAT, "post", "snn", "--from", "watchdog", "--to", "alexis", "--kind", "alert", "--text", "WATCHDOG: " + text], capture_output=True)
    # same alert to the lead so it lands in the lead's context and gets a verdict
    subprocess.run(["python3", CHAT, "post", "snn", "--from", "watchdog", "--to", "lead", "--text", "WATCHDOG (lead: answer alexis with a one-line verdict): " + text], capture_output=True)
def newest_mtime():
    m = 0
    for pat in ("sja/atom/v1*/*.*", "n1*/*", "n2*/*", "logs/oc_*", "PLAN*.md", "sja/atom/v1*/*/*.*", "tasks/*", "tools/*"):
        for f in glob.glob(os.path.join(ROOT, pat)):
            try: m = max(m, os.path.getmtime(f))
            except OSError: pass
    return m
tok = {}
def busy(t):  # a python child of THIS agent using CPU = agent is legitimately waiting
    rows = [l.split(None, 4) for l in sh("ps -eo pid,ppid,pcpu,args").splitlines()[1:] if len(l.split(None, 4)) >= 5]
    par = {r[0]: r[1] for r in rows}; kids = set(); frontier = {str(t.get("pid"))}
    while True:
        new = {r[0] for r in rows if r[1] in frontier and r[0] not in kids}
        if not new: break
        kids |= new; frontier |= new
    return any(float(r[2]) > 3.0 and "python" in r[4] and "/snn/" in r[4] and "chat.py" not in r[4] for r in rows if r[0] in kids)
def stall_check(kids, ag):
    # free-tier agents hang silently: token counter (↑Nk in the terminal footer) unchanged 6+ min = stalled
    for t in kids:
        nm = t["name"].split("-", 1)[1]
        if t["name"].startswith("agy-"): continue  # agy agents sleep on timers
        if ((ag.get(nm) or {}).get("status") or (ag.get(nm) or {}).get("state")) in ("done", "error"): continue
        m = re.findall(r"↑([0-9.]+k?)", sh("hc read " + t["address"]))
        oc = os.path.join(ROOT, "logs", f"oc_{nm}.jsonl")
        cur = m[-1] if m else (str(os.path.getsize(oc)) if os.path.exists(oc) else "0")
        v, t0 = (tok.get(nm) or (None, time.time()))[:2]
        busy_job = busy(t) or ("runner" in nm and any(float(r[2]) > 3.0 and ".venv_gpu/bin/python" in r[4] for r in [l.split(None, 4) for l in sh("ps -eo pid,ppid,pcpu,args").splitlines()[1:] if len(l.split(None, 4)) >= 5]))
        if v != cur or busy_job: tok[nm] = (cur, time.time(), 0); continue  # thinking or waiting on a running job
        idle = time.time() - t0; pings = tok[nm][2] if len(tok.get(nm, ())) > 2 else 0
        if idle > 600:
            alert("stall" + nm, f"agent {nm} STALLED {int(idle/60)} min (no tokens, no job running; pinged {pings}x). Report only: token_cap.py owns kill/respawn.", cool=1800)
        elif m and idle > 240 and pings < 2 and time.time() - tok.get(nm + "_p", 0) > 240:
            sh("hc send " + t["address"] + " " + shlex.quote("WATCHDOG PING: no progress for 4 min. Post a one-line status to lead (chat.py post snn --from " + nm + " --to lead) and continue; if blocked, say what blocks you."))
            tok[nm + "_p"] = time.time(); tok[nm] = (v, t0, pings + 1)
            alert("ping" + nm, f"pinged {nm} (no tokens/files/jobs for {int(idle/60)} min).", cool=600)
def respawn(nm, addr):
    # auto-respawn a stalled free agent (max 2 times) with a continuation task; never for agy/claude
    reg = [json.loads(l) for l in open(os.path.join(ROOT, "spawn_registry.jsonl"))] if os.path.exists(os.path.join(ROOT, "spawn_registry.jsonl")) else []
    base = re.sub(r"r\d+$", "", nm)
    mine = [r for r in reg if re.sub(r"r\d+$", "", r["argv"][1]) == base]
    if not mine or len(mine) > 2: return alert("norespawn" + nm, f"agent {nm} stalled; no respawn (registry missing or 2 respawns used). Needs lead.", cool=3600)
    r = mine[-1]; a = r["argv"]; tf = a[a.index("--task-file") + 1]
    new = os.path.join(ROOT, "tasks", f"{base}_resume{len(mine)}.md")
    tpath = tf if os.path.isabs(tf) else next((p for p in (tf, os.path.join(os.path.dirname(os.path.dirname(ROOT)), tf)) if os.path.exists(p)), tf)
    open(new, "w").write(open(tpath).read() + "\nRESUME NOTE (watchdog): the previous attempt stalled silently. Read comm/" + base + "/STATE.md and the files already written in your folder, do NOT redo them, continue from where it stopped, post a progress line every 8 min.\n")
    a2 = list(a); a2[1] = f"{base}r{len(mine)}"; a2[a2.index("--task-file") + 1] = new
    stalled_model = r.get("model") or (a[a.index("--model") + 1] if "--model" in a else None)
    stalled_prov = r.get("provider") or ({"spawn_kilo.py": "kilo", "spawn_copilot.py": "copilot"}.get(r["spawner"]) or (stalled_model.split("/")[0] if stalled_model and "/" in stalled_model else None))
    if stalled_model:
        subprocess.run(["python3", os.path.join(ROOT, "spawn_auto.py"), "--report-fail", stalled_model], capture_output=True, text=True, timeout=30)
    # every pi-based agent respawns through the single spawner
    spawner = "spawn_auto.py"
    if "--model" in a2:
        i = a2.index("--model"); del a2[i:i + 2]
    if "--role" in a2 and a2[a2.index("--role") + 1] not in ("worker", "sublead"):
        a2[a2.index("--role") + 1] = "worker"
    if stalled_prov:
        a2.extend(["--skip-provider", stalled_prov])
    sh(f"hc kill {addr}")
    subprocess.run(["python3", os.path.join(ROOT, spawner)] + a2, cwd=r["cwd"], capture_output=True, text=True, timeout=180)
    alert("respawn" + nm, f"agent {nm} stalled (no token change 6 min): reported fail for {stalled_model or '?'}, killed and respawned as {a2[1]} via {spawner} (skipping {stalled_prov or 'none'}).", cool=60)
def tick():
    try: terms = json.loads(sh("hc ls"))["terminals"]
    except Exception: return
    try: ag = json.load(open(AG))["agents"]
    except Exception: ag = {}
    kids = [t for t in terms if re.match(r"(agy|copilot|kilo|pi)-", t["name"]) and t.get("status") != "done"]
    working = [t for t in kids if t.get("status") == "working"]
    for t in kids:
        nm = t["name"].split("-", 1)[1]
        st = (ag.get(nm) or {}).get("status") or (ag.get(nm) or {}).get("state") or "?"
        if t.get("status") != "working" and st not in ("done", "error") and t.get("agent") != "bash":
            alert("idle" + nm, f"agent {nm} is IDLE (terminal {t['address']} not working) but not marked done. It does not read messages: read its output / respawn.")
    stall_check(kids, ag)
    procs = [l.split(None, 4) for l in sh("ps -eo pid,etime,pcpu,rss,args").splitlines()[1:] if (".venv/bin/python" in l or ".venv_gpu/bin/python" in l) and ("run_" in l or "b2fix_" in l)]
    for p in procs:
        et = p[1]; mins = (int(et.split(":")[-2]) + 60 * int(et.split(":")[-3].split("-")[-1]) if et.count(":") == 2 else int(et.split(":")[0])) if ":" in et else 0
        if mins >= 5 and float(p[2]) < 3.0:
            alert("hung" + p[0], f"run PID {p[0]} up {et} at {p[2]}% CPU: looks HUNG ({p[4][:90]}).")
    agents_alive = bool(sh("ps -eo args | grep -E '^(opencode run|kilo run)' | grep -v grep").strip())  # free agents have no panel status
    # comm/PAUSED marks an intentional pause (remove it to re-arm the empty alert)
    if not working and not procs and not agents_alive and not os.path.exists(os.path.join(ROOT, "PAUSED")):
        alert("empty", "NOTHING is running: no working agent and no run process.")
    if working and time.time() - newest_mtime() > 900 and not procs:
        alert("quiet", f"{len(working)} agent(s) 'working' but no file written for 15+ min and no run process.")
    harness_check(kids)
    bloat_check()
def harness_check(kids):
    # verify the shared AGENTS.md symlink (pi is the only harness) resolves
    p = "~/.pi/agent/AGENTS.md"
    if not os.path.exists(os.path.expanduser(p)):
        alert("hlink" + p, f"shared rules link broken/missing: {p}", cool=3600)
    if not kids: return
    reg = {}
    if os.path.exists(os.path.join(ROOT, "spawn_registry.jsonl")):
        for l in open(os.path.join(ROOT, "spawn_registry.jsonl"), errors="replace"):
            try:
                r = json.loads(l); a = r.get("argv") or []
                if len(a) >= 2: reg[a[1]] = r
            except Exception: pass
    ps_rows = sh("ps -eo args").splitlines()[1:]
    for t in kids:
        nm = t["name"].split("-", 1)[1]
        if nm in ("wsl", "species-dist") or t["name"].startswith("login-"): continue
        if nm in reg and reg[nm].get("spawner") != "spawn_auto.py":
            alert("hspawn" + nm, f"agent {nm} spawned via {reg[nm].get('spawner')} instead of spawn_auto.py", cool=3600)
        for line in ps_rows:
            if f"--name {nm} " in line or f"'{nm}' agent" in line:
                if " -c " in line or ("One-step rule" not in line and "ok." not in line):
                    alert("hrule" + nm, f"agent {nm} missing quota-saving harness prompt (no One-step/ok. rule or stale -c).", cool=3600)
                break
def bloat_check():
    # hourly check: prune stale resume task files (>24h) + old oc logs (>7d) and alert if agy_lab > 25 GB
    now = time.time()
    if now - last.get("bloat_ts", 0) < 3600: return
    last["bloat_ts"] = now
    for p in glob.glob(os.path.join(ROOT, "tasks", "*_resume*.md")):
        try:
            if now - os.path.getmtime(p) > 86400: os.remove(p)
        except OSError: pass
    for p in glob.glob(os.path.join(ROOT, "logs", "oc_*.jsonl")):
        try:
            if now - os.path.getmtime(p) > 7 * 86400: os.remove(p)
        except OSError: pass
    agy_lab = os.path.dirname(ROOT)
    kb = int((sh(f"du -sk {shlex.quote(agy_lab)}").split() or ["0"])[0])
    if kb > 25 * 1024 * 1024:
        alert("bloat", f"agy_lab/ is {kb/1048576:.1f} GB (>25 GB): run cleanup of old checkpoints/adapters.", cool=21600)
if __name__ == "__main__":
    open("/tmp/watchdog.pid", "w").write(str(os.getpid()))
    while True:
        try: tick()
        except Exception as e: open(LOG, "a").write(f"err {e}\n")
        time.sleep(120)
