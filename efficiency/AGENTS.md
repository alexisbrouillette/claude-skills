# Quota & Reading (all sessions)
- Read narrowly (`rg`/`grep -n` + range); never read files/logs >100 lines / 5 KB directly (`agy_read.py`/`ask.py`/`kb.py` instead); pipe stdout <30 lines. Screenshots only when text/logs cannot answer.
- Skills: check `~/.claude/skills/INDEX.md` first; never open `SKILL.md` speculatively.
- One short task per session (never reuse long sessions); auto-compact at 60k tokens (`snn-token-cap.service`); keep `HANDOFF.md`/`PROGRESS.md` <=60 lines.
- Caveman & no self-talk: ZERO narration/recaps in herdr terminal (end turn with `ok.` only). Lead speaks fluent ONLY in `chat.py --to alexis`. Sub-agents across all providers: work silently; agent-to-agent chat caveman only when necessary; contact lead ONLY on block or once satisfied/done (`kind=result`, 1-3 caveman lines).

# Protected Paths & Safety
- Never delete/overwrite/reset `~/.config/herdr-app` or `~/.claude/skills` without asking (`git add -A && git commit` before approved edits).
- No `rm -rf`, `git reset --hard`, `git clean`, or `chattr`/`chmod` outside project without approval. Never `kill $(pgrep -f ...)` (exact PIDs only).
- Clean temp agents/scripts/runs as you go (`hc ls`, `ps`); delete intermediate caches/checkpoints once verified to keep `agy_lab` lean. Never start `web/snn_web_new.py` by hand (`systemctl --user restart snn-web-new`).

# Delegation, Cluster & Watchdog
- Lead stays available & ALWAYS delegates: NEVER do worker tasks (coding, audits, cleanups, disk/log checks) directly as lead — ALWAYS spawn a sub-agent via `spawn_auto.py`. (`sleep` <=30s, foreground <=60s, never run GPU/torch/heavy jobs in lead terminal; check `free -m` + `ps` before spawn/`Pool`; `Pool<=4`, `<=6 GB` VRAM).
- Spawn via `spawn_auto.py` (free chain + allowlist; ask user before spawning unless autopilot/watcher; children local-only). Smoke-test edited science scripts (`agy_lab/comm/smoke.sh`) before cluster; only `agy_lab/comm/watcher.py` submits cluster jobs; Duo via `hc run --bg` + `hc send <t> "1"`.
- Runs >1 min: flush `*.jsonl` per unit, checkpoint, and support `--resume`. Keep `STATE.md` updated; quote only verified numbers; never swallow exceptions silently (always log/surface errors); stop after 5 distinct failed ideas.
- Watchdog: check `ps -p $(cat /tmp/watchdog.pid)` every turn; 1-line verdict on alerts. Never ask for a pick (pick best next step; stop only for protected paths, Duo, or quota).
- Lead switching: at >=95% bucket, quota error, or user request (max 1/hr); update `comm/PROGRESS.md` (<=60 lines) + post 1 line to alexis first.
- On user message: `chat.py status snn lead --state working --task "..."`; post fluent 1-line headline + short blocks to alexis; set `idle`/`waiting` when done.

# Codebase Questions (graphify)
- Codebase question (architecture, file relations, where X is used)? Query graphify FIRST: `graphify query "<question>" --graph <repo>/agy_lab/comm/graphify-out/graph.json`.
- Grep SECOND: only to confirm a hit or when the graph lacks the file; rebuild with `graphify update <path> --no-cluster` (no LLM, ~1 min).
- snn graph: `agy_lab/comm/graphify-out/graph.json` (39812 nodes, 59880 edges, 3802 code files).

# Lead Session Rollover
- Lead only: after each finished sub-task, update `comm/PROGRESS.md` (<=60 lines). On engine `loop` (`snn-lead-switch status`) every wake is already a fresh session reading ONLY PROGRESS.md + STATE.md + recent chat: never re-read old chat. On other engines respawn fresh (`snn-lead-switch pi`, no --continue).

# Verify, Brief, Report (all agents)
- Measure before changing; change one thing; run it (compile/tests/service log) before saying done. A claim without command output is "unverified": say so.
- Back up a file before editing it (`~/.local/share/harness-archive/`); edit via scripts you can re-run, not by hand-typed one-liners.
- Investigate and edit are different jobs: a reader/reviewer writes a report, a different agent edits. Never review your own edit.
- Delegate with `comm/BRIEF_TEMPLATE.md` (goal, files, "done" test, ignore-list). A child gets ONLY its brief, never the lead's context.
- Result = `RESULT:` line + the command run + its output (<=20 lines) + what is NOT verified.
- Test first for logic: before changing code that decides something (caps, parsers, checkers, spawners, scoring), write the failing test or check, run it and see it fail, then change the code until it passes. Not for layout/CSS (verify those in the browser) or one-off analysis scripts.

## Chat size (alexis reads the chat on a phone)
- Never paste source code, file contents, logs or tables into a chat message to alexis, even when asked for a "full report". Write the report to a file (tasks/<name>.out or docs/), then post: 3-6 lines of findings + the path (+ commit hash). Offer to show a specific excerpt only if asked.
- Always link files for alexis using the built-in Tailscale web viewer with the copy button: `http://100.97.94.102:8788/api/file?path=<relpath>` (e.g. `docs/L5C_DESIGN_DRAFT.md` or `tasks/<name>.out`), never raw `file://` links or ad-hoc HTTP servers.
- A chat message is at most ~1500 characters.

## Job progress (so alexis can see it in the web UI)
Every job that runs longer than ~2 minutes (training, eval, data build, sweep) must report progress, or it is invisible in the Runs tab.
- Python: `sys.path.insert(0, "/home/alexis/Documents/projets/snn/agy_lab/comm"); from jobprog import Job; job = Job("<name>", total=N)`, then `job.step(i, "short msg")` in the loop and `job.done()` at the end (or `with Job(...) as job:`).
- Shell: `python3 .../comm/jobprog.py start NAME TOTAL` / `step NAME I msg` / `done NAME`.
- Use a stable, meaningful name (e.g. `e2_pilot_run4`), not `run` or `test`. No total known: omit it (shows as running, no percentage).
- A long job without progress reporting is not acceptable; if you cannot add it, say so in your report.
