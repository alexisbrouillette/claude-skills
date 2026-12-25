#!/usr/bin/env python3
import os as _o; _o.environ["PATH"] = _o.path.join(_o.path.dirname(_o.path.abspath(__file__)), "bin") + ":" + _o.environ["PATH"]  # sshguard: use the safe ssh shim
"""No-LLM supervisor (costs zero Claude/agy quota). Every 60 s: (1) auto-approve safe pending requests from cp-tester,
(2) keep exactly one GPU allocation alive (re-run alloc.sh when none exists and work is waiting), (3) when new results land,
regenerate TRIED.md and write REPORT.md (compact table + deltas vs control). Log: comm/watcher.log"""
import glob, json, os, subprocess, time
here = os.path.dirname(os.path.abspath(__file__)); seen = set(os.path.basename(f) for f in glob.glob(f"{here}/results/*.json"))
OK_SCRIPTS = {"grow7_diag.py", "grow7_stab.py"}
def log(m): open(f"{here}/watcher.log", "a").write(time.strftime("%H:%M ") + m + "\n")
def sh(c): return subprocess.run(c, shell=True, capture_output=True, text=True, timeout=60).stdout.strip()
def report():
    rows = []
    for f in sorted(glob.glob(f"{here}/results/*.json"), key=os.path.getmtime)[-40:]:
        d = json.load(open(f)); r = d.get("result")
        if r and (d["id"].startswith(("stab-", "cp-", "lad", "homeo", "depth", "sh-", "tr-", "ed-", "sp-", "sp2-","pa-")) or "geglu" in d["id"]): rows.append((d["id"], r.get("bpc"), r.get("best_bpc"), f'adds={r.get("adds", r.get("ops_per_tok"))} MACs={r.get("macs")} W={r.get("w_total", r.get("nnz"))}', r.get("edges"), d["request"].get("baseline", "")))
    ref = {i: b for i, b, *_ in rows}
    out = ["# REPORT (auto, final bpc is the honest number; seed noise ~0.03)", "id | final | best | ops/tok | edges | delta vs baseline-of"]
    for i, b, bb, o, e, base in rows:
        out.append(f"{i} | {b} | {bb} | {o} | {e} | " + (f"{b - ref[base]:+.3f} vs {base}" if base in ref and b is not None else "-"))
    open(f"{here}/REPORT.md", "w").write("\n".join(out))
L5_TEMPLATE = f"{here}/l5_trillium.sbatch"
def render_l5(config="sja/scheduler/configs/pilot_scheduler_s42.json"):
    """L5 dry-run render only: prints the sbatch script that WOULD be submitted. Never calls sbatch."""
    src = open(L5_TEMPLATE).read()
    if "DRY_RUN=${DRY_RUN:-1}" not in src: raise SystemExit("L5 template missing DRY_RUN default")
    return src.replace("CONFIG=${CONFIG:-sja/scheduler/configs/pilot_scheduler_s42.json}", f"CONFIG=${{CONFIG:-{config}}}")
if __name__ == "__main__" and "--render-l5" in __import__("sys").argv:
    print(render_l5()[:400]); raise SystemExit(0)
L6_TEMPLATE = f"{here}/l6_trillium.sbatch"
def render_l6(config="sja/milestone5/l6_column_config.json"):
    """L6 dry-run render only: returns the sbatch script that WOULD be submitted. Never calls sbatch."""
    src = open(L6_TEMPLATE).read()
    if "DRY_RUN=${DRY_RUN:-1}" not in src: raise SystemExit("L6 template missing DRY_RUN default")
    return src.replace("CONFIG=${CONFIG:-sja/milestone5/l6_column_config.json}", f"CONFIG=${{CONFIG:-{config}}}")
if __name__ == "__main__" and "--render-l6" in __import__("sys").argv:
    print(render_l6()[:400]); raise SystemExit(0)
while True:
    try:
        for f in glob.glob(f"{here}/pending/*.json"):
            r = json.load(open(f))
            if r["agent"] == "cp-tester" and r["script"] in OK_SCRIPTS and r["steps"] <= 20000 and r.get("baseline"):
                r["prio"] = 3; json.dump(r, open(f"{here}/requests/{r['id']}.json", "w"), indent=1); os.remove(f); log("auto-approved " + r["id"])
        work = glob.glob(f"{here}/requests/*.json") or glob.glob(f"{here}/running/*.json")
        if work and not sh("ssh rorqual \"squeue -h -u \\$USER -o %T\""):
            log("no allocation, requesting"); log(sh(f"{here}/alloc.sh 2>&1 | tail -1"))
        now = set(os.path.basename(f) for f in glob.glob(f"{here}/results/*.json"))
        if now - seen:
            seen = now; subprocess.run(["python3", f"{here}/make_tried.py"], capture_output=True); report(); log("report updated")
    except Exception as e: log("error " + repr(e)[:150])
    time.sleep(60)
