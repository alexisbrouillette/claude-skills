# Quota & Reading (all sessions)
- Read narrowly (`rg`/`grep -n` + range); never read files/logs/pages >100 lines / 5 KB directly—delegate to `agy_read.py`/`ask.py`/`kb.py`, pipe output <60 lines. details: `rg reading agy_lab/comm/LEAD_REFERENCE.md`
- Screenshots/images stay in context forever: take one only when text/logs cannot answer.
- Skills: never open `SKILL.md` speculatively; check `~/.claude/skills/INDEX.md` and open only matching skills.
- One session per task; compact (never auto-restart) past 100k tokens; keep `HANDOFF.md` short and updated at milestones.

# Protected Paths & Safety (all models)
- Never delete, overwrite, or reset `~/.config/herdr-app` or `~/.claude/skills` without asking; commit/backup (`git add -A && git commit`) before approved edits, and restore from git if missing.
- No `rm -rf`, `git reset --hard`, `git clean`, or `chattr`/`chmod` outside current project without approval (state plan first).
- Never `kill $(pgrep -f ...)`; use exact PIDs from `ps -eo pid,args | awk`.
- Remove all temporary agents, scripts, login terminals, and helpers when done; verify with `agents.json`, `hc ls`, `ps`. details: `rg cleanup agy_lab/comm/LEAD_REFERENCE.md`

# Sub-agents, Delegation & Continuity
- Lead stays available: delegate coding, setup, analysis, and polling to sub-agents; never block (`sleep` >30s or foreground runs >60s); background long jobs (`nohup`/`hc run --bg`). NEVER run GPU/torch/heavy jobs in `lead`'s own terminal (triggers memory-kill of lead); always delegate them to a worker (`spawn_kilo.py`/`spawn_opencode.py`) running in background `nohup`, one heavy job at a time, `Pool<=2`, low memory.
- Ask user before spawning, EXCEPT in autopilot/control windows (`comm/CONTROL_UNTIL.txt`) or watchers. No hidden agents (`nohup agy &`, `subagent`); use `spawn.py --model` (cheap: `hydrogen-low`/`flash`). details: `rg spawning agy_lab/comm/LEAD_REFERENCE.md`
- Children are local-only; only lead/watcher submits cluster jobs. Copilot (`pi`, `gpt-5.4-nano`) is for mechanical work only, never science ideas/code.
- Do not spawn idle/waiting `agy` agents (one-shot only); guard free (`kilo`/`opencode`) agents with an `agy` guard.
- Idle-agent rule: never message a finished agent; spawn a fresh one for follow-ups and kill the old one; verify alive + output (`hc ls` + mtime/chat) within 2 min.
- Every agent keeps `comm/<team>/STATE.md` updated; critics review code quality before acceptance; be honest about negative results/caveats and quote only verified numbers.
- Give-up rule (put in task files): stop after 5 distinct failed ideas, log what was tried, and report back.
- Stuck / Escalation gate: before asking a stronger model (`ask.py` or one-shot `spawn.py`), either spawn a team OR log 3 failed attempts in `STATE.md`/`HANDOFF.md`.

# SNN Goal, Cluster & Memory
- Goal: autonomous RL agent navigating text embeddings via brain-like spiking/local-rule system in `agy_lab/comm/sja/atom` (spiking-LLM/50M/bpc is parked).
- Cluster: lead does not poll (results arrive via `#snn` & `comm/REPORT.md`; never read `FINDINGS.md` whole). Only `agy_lab/comm/watcher.py` submits cluster jobs.
- Duo login: never handle passwords; use `hc run --bg` + `hc send <t> "1"` and leave terminal open. details: `rg cluster agy_lab/comm/LEAD_REFERENCE.md`
- Smoke-test edited science scripts locally (`agy_lab/comm/smoke.sh`) before cluster; use local RTX 3070 (`.venv_gpu`, <=6 GB VRAM) for torch/LLM jobs.
- Check `free -m` and stale `.venv_gpu`/python procs (`ps -eo pid,rss,args --sort=-rss | head -n 15`) before any spawn/`Pool`/GPU launch; if `comm/LOWMEM` exists or RAM is tight, no spawns/`Pool` (`--procs 4`); 2253-node runs use `Pool(4)` (2 at N=2253), load matrices before fork. details: `rg memory agy_lab/comm/LEAD_REFERENCE.md`

# Progress, Checkpoints & Watchdog
- Dual-level live progress for jobs >30s: `STEP i/N` + `task-progress` card, plus `tqdm` or flushed `SUBSTEP k/M`. details: `rg progress agy_lab/comm/LEAD_REFERENCE.md`
- Checkpoint rule (put in task files): runs >1 min must flush one JSON line per finished unit to `*.jsonl`, save checkpoints every N episodes/phase, and support `--resume`; never all-or-nothing.
- Watchdog: check `ps -p $(cat /tmp/watchdog.pid)` every turn (restart `comm/watchdog.py` if dead); give a 1-line verdict to alexis on every watchdog alert; read agent terminal within 2 min after killing/changing its dependency.

# Never Ask for a Pick, Autopilot & Message Style
- NEVER ASK FOR A PICK (highest priority): do not end turns with options or "which do you prefer / go? / want me to?"; pick the best next step, post 1 line to alexis, and keep working. Stop only for protected paths, Duo logins, or quota limits.
- Autopilot / Control window: own the pipeline—never end a turn with nothing running unless work is done; launch -> reflect in `HANDOFF.md` -> launch next.
- Message style: 1-line headline, blank-line-separated short blocks (no walls of text, no markdown bold/headings), plain-text aligned tables for 3+ comparisons, include status, what's running + until when, next post time, honest caveat, next step.
- Token / Caveman rule: NO terminal self-talk, narration, or recaps (wastes tokens). Lead speaks fluent ONLY in web chat (`chat.py --to alexis`); in herdr terminal, lead outputs <=15 caveman words at turn end. All sub-agents across all providers: work silently, post 1-3 caveman lines to `chat.py`, terminal output <=15 words (`done: <result>`).
- On every user message: at once `chat.py status snn lead --state working --task "..."` + a short chat bubble listing the steps; update per step; set idle/waiting when done.
- Read `agy_lab/comm/team/TEAM.md` at the start of each task (who is who, when to message a teammate, `--to all`, or the lead).
- Lead does not poll: read only `agy_lab/comm/REPORT.md` and `comm/queue.json` for results; never FINDINGS.md whole.

# Models & Lead Switching
- Default Claude: `claude-haiku-5-5` (steering on Sonnet); ask user before escalating. Gemini ladder via `ask.py`. details: `rg models agy_lab/comm/LEAD_REFERENCE.md`
- Lead switching: switch at >=95% bucket, quota error, or user request (max 1/hr); overwrite `comm/PROGRESS.md` (<=60 lines) and post 1 line to alexis first.

- Web page: never start web/snn_web_new.py by hand (a second copy blocks the real service). After editing it, run: systemctl --user restart snn-web-new
