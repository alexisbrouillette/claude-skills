#!/usr/bin/env python3
"""Self-check for token_cap.py with fake pi sessions and an OpenCode log (no real agents touched)."""
import json, os, sqlite3, tempfile, time
import token_cap as tc

def usage_line(total):
    return json.dumps({"type": "message", "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                       "message": {"role": "assistant", "usage": {"totalTokens": total}}}) + "\n"

def step_line(total):
    return json.dumps({"type": "step_finish", "timestamp": int(time.time() * 1000),
                       "part": {"type": "step-finish", "tokens": {"total": total}}}) + "\n"

with tempfile.TemporaryDirectory() as td:
    cwd = "/fake/proj"
    sdir = os.path.join(td, "sessions", "--" + cwd.strip("/").replace("/", "-") + "--")
    os.makedirs(sdir)
    logs = os.path.join(td, "logs"); os.makedirs(logs)
    # 3 fake pi sessions: under cap, at cap, over hard stop
    fakes = {"alpha": 12000, "beta": 65000, "gamma": 510000}
    for name, tot in fakes.items():
        with open(os.path.join(sdir, f"{name}.jsonl"), "w") as f:
            f.write(json.dumps({"type": "session", "name": name}) + "\n")
            f.write(usage_line(tot - 1) + usage_line(tot))
    # OpenCode agent (without top-level model key, like spawn_opencode.py) + Pi-OpenCode agent + agy agent
    with open(os.path.join(logs, "oc_delta.jsonl"), "w") as f:
        f.write(step_line(1000) + step_line(70000))
    with open(os.path.join(sdir, "pi_oc.jsonl"), "w") as f:
        f.write(json.dumps({"type": "session", "prompt": "You are the 'pi_oc' agent (worker)"}) + "\n")
        f.write(usage_line(42000))
    agy_log = os.path.join(td, "brain", "conv1", ".system_generated", "logs")
    os.makedirs(agy_log)
    with open(os.path.join(agy_log, "transcript.jsonl"), "w") as f:
        f.write(json.dumps({"type": "USER_INPUT", "content": f"You are the 'agy_eps' agent in {cwd}"}) + "\n")
        f.write(json.dumps({"type": "PLANNER_RESPONSE", "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "input_tokens": 2000, "cache_read_tokens": 68000}) + "\n")
    tc.PI_SESSIONS = os.path.join(td, "sessions")
    tc.AGY_BRAIN = os.path.join(td, "brain")
    tc.OC_LOGS = logs
    recs = {n: {"argv": ["snn", n], "cwd": cwd, "model": "anthropic/x"} for n in fakes}
    recs["delta"] = {"argv": ["snn", "delta", "--model", "opencode-go/x"], "cwd": cwd}
    recs["pi_oc"] = {"argv": ["snn", "pi_oc"], "cwd": cwd, "model": "opencode-go/subq-savant-1.4-free"}
    recs["agy_eps"] = {"argv": ["snn", "agy_eps"], "cwd": cwd, "model": "gemini-4-hydrogen-low"}
    got = {n: t for n, t, _ in tc.measure(recs)}
    assert got == {"alpha": 12000, "beta": 65000, "gamma": 510000, "delta": 70000, "pi_oc": 42000, "agy_eps": 70000}, got
    # check_lead sends /compact (never kills) with cooldown
    sent = []
    orig_live, orig_run, orig_log = tc.live_leads, tc.subprocess.run, tc.log
    tc.live_leads = lambda: [{"address": "t208", "name": "lead-wsl", "agent": "antigravity", "cwd": cwd}]
    tc.subprocess.run = lambda cmd, **kw: sent.append(cmd)
    tc.log = lambda rec: None
    try:
        seen = {}
        tc.check_lead(True, seen, 1000.0)
        assert sent == [[tc.HC, "send", "t208", "/compact"]], sent
        tc.check_lead(True, seen, 1100.0)  # inside 600s cooldown
        assert len(sent) == 1
        # OpenCode lead: read newest lead session from sqlite, ignore worker & old lead
        dbp = os.path.join(td, "opencode.db")
        db = sqlite3.connect(dbp)
        db.execute("create table session(id text primary key, directory text, parent_id text, time_updated int)")
        db.execute("create table message(id text primary key, session_id text, time_created int, data text)")
        db.execute("create table part(id text primary key, session_id text, time_created int, data text)")
        db.execute("insert into session values('old','/fake/proj',null,1),('worker','/fake/proj',null,3),('lead','/fake/proj',null,5)")
        for sid, prompt, total, ts in (("old", "You are 'lead' of SNN on opencode", 90000, 2),
                                       ("worker", "You are the 'w' agent", 90000, 4),
                                       ("lead", "You are 'lead' of SNN on opencode", 70000, 6)):
            db.execute("insert into part values(?,?,?,?)", (sid + "p", sid, ts, json.dumps({"type": "text", "text": prompt})))
            db.execute("insert into message values(?,?,?,?)", (sid + "m", sid, ts, json.dumps({"role": "assistant", "tokens": {"total": total}})))
        db.commit(); db.close()
        tc.OC_DB = dbp
        assert tc.oc_lead_tokens(cwd) == 70000
        tc.live_leads = lambda: [{"address": "t300", "name": "lead-wsl", "agent": "opencode", "cwd": cwd}]
        seen = {}
        tc.check_lead(True, seen, 2000.0)
        assert sent[-1] == [tc.HC, "send", "t300", "/compact"], sent
        tc.check_lead(True, seen, 2100.0)  # cooldown
        assert len(sent) == 2
    finally:
        tc.live_leads, tc.subprocess.run, tc.log = orig_live, orig_run, orig_log
    assert tc.decide(12000, 0) is None
    assert tc.decide(65000, 0) == "cap"
    assert tc.decide(510000, 0) == "hard_stop"
    assert tc.decide(None, 3600) == "time"
    assert tc.decide(None, 10) is None
    assert tc.decide(12000, 4000) == "time"
    # exempt parsing ignores comments and blanks
    tc.EXEMPT = os.path.join(td, "ex.txt")
    with open(tc.EXEMPT, "w") as f:
        f.write("# comment\ns7w\n\ns7_cpu\n")
    assert tc.load_exempt() == {"s7w", "s7_cpu"}
    # quota_burn.py smoke test on same temp dirs
    import quota_burn as qb
    qb.PI_SESSIONS, qb.AGY_BRAIN, qb.OC_LOGS = tc.PI_SESSIONS, tc.AGY_BRAIN, logs
    rows = qb.collect_burn(hours=24)
    assert len(rows) == 6, len(rows)
    txt, by_pm, _ = qb.summarize(rows)
    assert "pi/unknown" in txt and "agy/unknown" in txt and "delta" in txt
    # --record snapshot carries per-agent totals for the brake
    import io, sys
    from contextlib import redirect_stdout
    qb.BURN_LOG = os.path.join(td, "rec.jsonl")
    argv = sys.argv
    sys.argv = ["quota_burn.py", "--record"]
    try:
        with redirect_stdout(io.StringIO()):
            qb.main()
    finally:
        sys.argv = argv
    rec = json.loads(open(qb.BURN_LOG).read().strip().splitlines()[-1])
    exp = {}
    for ag, _prov, _m, s in rows:
        exp[ag] = exp.get(ag, 0) + qb.billable(s)
    assert rec["by_agent"] == exp, rec["by_agent"]
    # brake counts input+output (+weighted cacheRead), never totalTokens; one constant
    assert qb.CACHE_READ_WEIGHT == 0.1
    assert qb.billable({"input": 2000, "output": 100, "cache_read": 68000}) == 8900
    # per-agent burn brake: one agent's burn brakes only that agent, never a global PAUSED
    orig_run, orig_log = tc.subprocess.run, tc.log
    calls, logs = [], []
    tc.subprocess.run = lambda cmd, **kw: calls.append(cmd)
    tc.log = lambda rec: logs.append(rec)
    burn = os.path.join(td, "burn.jsonl")
    def snap(ts, agents):
        with open(burn, "a") as f:
            f.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(ts)),
                                "by_model": {}, "by_agent": agents}) + "\n")
    kills = lambda: [c[2] for c in calls if c[:2] == [tc.HC, "kill"]]
    try:
        snap(1000, {"w1": 10000, "w2": 5000})
        assert tc.check_burn_brake(True, {}, 1300.0, {"w1": "t99", "w2": "t98"}, set(), burn=burn) == set()  # 1 snapshot
        snap(1300, {"w1": 280000, "w2": 6000, "lead-wsl": 5000})
        seen = {}
        assert tc.check_burn_brake(True, seen, 1300.0, {"w1": "t99", "w2": "t98"}, set(), burn=burn) == {"w1"}
        assert kills() == ["t99"], calls  # w2 untouched, no lead
        assert not os.path.exists(os.path.join(td, "PAUSED"))  # never the global brake
        n = len(calls)
        assert tc.check_burn_brake(True, seen, 1400.0, {"w1": "t99", "w2": "t98"}, set(), burn=burn) == {"w1"}
        assert len(calls) == n, calls  # cooldown: no second kill
        # lead over its own limit: warned + /compact, never killed
        calls.clear()
        snap(1600, {"w1": 280000, "w2": 6000, "lead-wsl": 300000})
        seen = {}
        assert tc.check_burn_brake(True, seen, 1600.0, {"lead-wsl": "t7"}, set(), burn=burn) == {"lead-wsl"}
        assert [tc.HC, "send", "t7", "/compact"] in calls and kills() == [], calls
        n = len(calls)
        tc.check_burn_brake(True, seen, 1700.0, {"lead-wsl": "t7"}, set(), burn=burn)
        assert len(calls) == n, calls  # lead compact cooldown
        # exempt agent is never killed
        calls.clear()
        snap(1900, {"w1": 280000, "w2": 290000, "lead-wsl": 301000})
        assert tc.check_burn_brake(True, {}, 1900.0, {"w2": "t98"}, {"w2"}, burn=burn) == {"w2"}
        assert kills() == [] and logs[-1]["action"] == "exempt", logs[-1]
        assert tc.check_burn_brake(True, {}, 2000.0, {"w1": "t99"}, set(), burn=os.path.join(td, "none.jsonl")) == set()
        # exited terminal: skipped silently, no alert and no repeat next window
        calls.clear(); logs.clear()
        snap(2200, {"gone": 10000})
        snap(2300, {"gone": 310000})
        seen = {}
        assert tc.check_burn_brake(True, seen, 2300.0, {}, set(), burn=burn) == set()
        assert calls == [] and logs == [], (calls, logs)
        assert tc.check_burn_brake(True, seen, 2400.0, {}, set(), burn=burn) == set()
        assert calls == [] and logs == [], (calls, logs)
    finally:
        tc.subprocess.run, tc.log = orig_run, orig_log
    # agy and antigravity are one provider bucket
    with open(burn, "a") as f:
        f.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "by_model": {"agy/m": {"total": 100}, "antigravity/n": {"total": 50}}}) + "\n")
    assert tc.provider_totals(burn) == {"antigravity": 150}, tc.provider_totals(burn)
    # same session in pi jsonl (antigravity) + agy transcript -> counted once, agy row kept
    dup = [("a", "antigravity", "m1", {"total": 100}), ("a", "agy", "m2", {"total": 100}), ("b", "pi", "m3", {"total": 50})]
    dd = qb._dedupe_rows(dup)
    assert len(dd) == 2 and [r[1] for r in dd] == ["agy", "pi"], dd
    assert tc.HC == os.path.expanduser("~/.local/bin/hc") and os.access(tc.HC, os.X_OK)
    assert '"hc"' not in open(tc.__file__).read()
    print("test_token_cap: OK")

# dead children: terminal gone + never posted -> DIED; posted something or still live -> quiet
now0 = time.time()
mk = lambda ago: time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now0 - ago))
recs0 = {"dead1": {"ts": mk(1200)}, "talked": {"ts": mk(1200)}, "alive": {"ts": mk(1200)}, "fresh": {"ts": mk(30)},
         "old": {"ts": mk(20 * 3600)}, "nots": {}, "leadx": {"ts": mk(1200)}}
rows0 = [{"from": "talked", "ts": now0 - 600}, {"from": "dead1", "ts": now0 - 5000}]
got = tc.dead_children(recs0, {"alive"}, rows0, now0)
assert [n for n, _ in got] == ["dead1"], got  # no session known, 20 min old, never posted
young = {"dead1": {"ts": mk(600)}}
assert tc.dead_children(young, set(), [], now0) == []  # no session known and < 15 min: not dead yet
import tempfile as _t2
_sf = _t2.NamedTemporaryFile(delete=False); _sf.close()
os.utime(_sf.name, (now0 - 60, now0 - 60))  # session touched 1 min ago -> still alive
assert tc.dead_children({"dead1": recs0["dead1"]}, set(), rows0[:1], now0, (), {"dead1": _sf.name}) == []
os.utime(_sf.name, (now0 - 900, now0 - 900))
assert [n for n, _ in tc.dead_children({"dead1": recs0["dead1"]}, set(), rows0[:1], now0, (), {"dead1": _sf.name})] == ["dead1"]
print("dead_children OK")

# first_call_tokens: fast-growing fresh child (small first call) is not 'started big'; reloaded old session is
import tempfile as _tf
with _tf.TemporaryDirectory() as _d:
    small = os.path.join(_d, "small.jsonl"); big = os.path.join(_d, "big.jsonl")
    ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    for path, first in ((small, 2400), (big, 80000)):
        with open(path, "w") as f:
            f.write(json.dumps({"type": "session", "timestamp": ts}) + "\n")
            f.write(json.dumps({"type": "message", "message": {"role": "assistant", "usage": {"input": first, "cacheRead": 0, "output": 5, "totalTokens": first}}}) + "\n")
            f.write(json.dumps({"type": "message", "message": {"role": "assistant", "usage": {"input": 40000, "totalTokens": 40000}}}) + "\n")
    assert tc.first_call_tokens(small) == 2400 and tc.first_call_tokens(big) == 80000
    tc.GROWTH_FILE = os.path.join(_d, "g.json")
    posted = []
    _orig = tc.subprocess.run
    tc.subprocess.run = lambda *a, **k: posted.append(a[0]) or type("R", (), {"returncode": 0})()
    tc.growth_watch({"fresh": 40000, "reloaded": 80000}, {}, time.time(), True, {"fresh": small, "reloaded": big}, {"fresh", "reloaded"})
    tc.subprocess.run = _orig
    texts = " ".join(" ".join(p) for p in posted)
    assert "reloaded" in texts and "GROWTH ALERT fresh" not in texts, texts
print("growth first-call OK")

def test_untracked_jobs():
    import token_cap as tc
    base = {"source": "pid", "pct": None, "total": None, "elapsed_s": 900, "log_path": "", "pid": 5}
    run = [dict(base, name="train_x", cmd="python train_x.py"),
           dict(base, name="mem_watch", cmd="python agy_lab/comm/mem_watch.py"),
           dict(base, name="srv", cmd="python3 /tmp/e1_dl_srv.py"),
           dict(base, name="tracked", cmd="python train_y.py", tracked=True),
           dict(base, name="young", cmd="python train_z.py", elapsed_s=60),
           dict(base, name="pcted", cmd="python train_w.py", pct=10.0)]
    got = [g[0] for g in tc.untracked_jobs(run, 0)]
    assert got == ["train_x"], got
    print("untracked_jobs OK")

test_untracked_jobs()
