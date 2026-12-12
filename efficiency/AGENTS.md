# Keep Claude usage low (applies to every session)

Every turn re-reads the whole conversation, so big reads and long sessions are what burn the quota.
- Read narrowly: `rg`/`grep -n` then read a line range. Never read a whole large file or doc "to be safe"; no `cat` of big outputs (pipe through `head`/`tail`/`rg`).
- Screenshots and images stay in context for the rest of the session: take one only when it answers a question text cannot, and prefer `herdr-app status`/`ls` or logs.
- **Delegate reading to Antigravity (hard rule).** Never read into your own context a file, notebook, web page, paper, log or command output that is over ~150 lines / ~8 KB, unless you must edit it. Instead run Flash on it (quota-checked, quotes re-verified, ~14 s):
  - files, notebooks, remote files, logs: `python3 ~/.claude/skills/antigravity/scripts/agy_read.py PATH|- --ask "question"` (`-` = stdin, e.g. `ssh fir cat f | agy_read.py - --ask ...`)
  - papers, blog posts, docs URLs: `python3 ~/.claude/skills/research-kb/scripts/kb.py read URL --ask "question"`
  - Trust only the ✓ lines. Read a small range yourself only for the lines you will edit or quote. Tests and independent reviews also go to `agy` (skill `antigravity`).
- One session per task or project. Suggest a fresh session when the topic changes or the context is large (past ~100k tokens).
- Skills: do not open SKILL.md files speculatively. `~/.claude/skills/INDEX.md` is a one-screen table of when each skill applies; open only the skill(s) that match the request.
- Use the cheapest thing that works: `grep` before reading, one command with several checks instead of many small calls, short answers.

# Sub-agents and teams (applies to every session, parent and children)
- **Ask the user before spawning any agent** (how many, roles, model, permissions, quota). No hidden background agents (`nohup agy &`, the `subagent` tool): every child goes through `~/.claude/skills/agent-chat/scripts/spawn.py` into a group with a visible panel. Full how-to: `~/.claude/skills/agent-chat/SKILL.md`.
- Children are local-only. Only the parent submits cluster jobs (ssh/srun/sbatch). Children request runs, the parent runs them.
- **Every agent, parent or child, follows our skillset:** these rules (low quota use, narrow reads, no speculative SKILL.md reads), `~/.claude/skills/INDEX.md` for which skill applies, `antigravity` for delegation, `research-kb` for citing papers, `plan-together` before state-changing work. Be honest about negative results and caveats; never forward unverified numbers.
- Talk through the group chat (`chat.py post/read/status`), log milestones, and keep a project log of what was tried.
- **Always track progress** of every long run (cluster or local): show a live task-progress card (`~/.claude/skills/task-progress/scripts/progress.py`, with a monitor that polls the logs) or tqdm. Training scripts must print `STEP i/N ...` lines. Report to the user where it is at (step, metric, speed, ETA) each time you check; never launch a run you cannot observe.
- **The lead never blocks.** Never `sleep` more than ~30 s in a tool call and never poll in long loops: it makes the lead unresponsive to the user. Waiting is delegated: background monitors write to files/cards, child agents or `chat.py read --wait` watch for results, and the lead checks quickly when it is its turn. Always answer the user first.

# Protected paths (hard rules, all models)
- Never delete, overwrite, reset or "clean up" anything under `~/.config/herdr-app` (layouts, mods, windows.json, shared.json) or `~/.claude/skills` without asking the user first. Never run `herdr-app` layout/mod reset or uninstall commands unasked.
- Before any approved edit there, make a backup or commit it (both dirs are git repos: `git add -A && git commit -m ...`). If something looks missing, check `git log`/`git diff` and restore, don't recreate.
- No `rm -rf`, `git reset --hard`, `git clean`, or `chattr`/`chmod` changes outside the current project without explicit approval. State the plan first (plan-together).

# SNN project: weekly quota mode (Claude + Antigravity), set Tue
- Lead does NOT poll. Results arrive via dispatcher -> #snn and comm/REPORT.md (auto, no LLM). Read only `agy_lab/comm/REPORT.md` and `comm/queue.json`; never FINDINGS.md whole.
- Supervisor `agy_lab/comm/watcher.py` (no LLM) auto-approves cp-tester requests (<=20k steps, with baseline) and re-requests the GPU allocation (1 allocation at a time, 3h full H100). Nothing else may submit cluster jobs.
- Antigravity (agy) agents: do not spawn idle/waiting ones; one-shot tasks only. Copilot (pi, gpt-5.4-nano) agents are free to use for mechanical work (submitting, formatting, tests), never for ideas or code changes to science scripts.
- Smoke-test any edited science script locally first: agy_lab/comm/smoke.sh [script] (uses ../.venv, CPU, ~1 min).
- Local CPU bench (no cluster needed): `cd agy_lab && ../.venv/bin/python local_lab.py --steps 3000 --seeds 3 --only a,b` (presets: `--list`), results in `comm/local_results.md`.

# Cluster login protocol (WSL lead, binding)
- Never handle passwords. To (re)connect a cluster: `hc run --bg --name login-<cluster> --cwd ~ bash -lc 'ssh <cluster>'`, read it with `hc read <t>`, and when the Duo menu shows `1. Duo Push` send `hc send <t> "1"`. The user accepts the push on the phone. Leave that terminal open: it holds the shared connection. Do this for narval, trillium-gpu, rorqual, fir when needed.

# Visible progress (WSL lead, binding, user asked)
- When the user writes, immediately set status (`python3 ~/.claude/skills/agent-chat/scripts/chat.py status snn lead --state working --task "<what I'm doing>"`) and post a short bubble to the chat (`chat.py post snn --from lead --to alexis --text "..."`) listing the steps; update it at each step and set `--state idle`/`waiting` when done. Keep terminal answers short too.
- **Dual-level live progress (user alexis, 12/11, binding, all agents and lead):** Every long-running job (>30 s) MUST stream clear, real-time, dual-level progress visible in the web UI Local Runs panel:
  1. **Overall task progress** (`STEP i/N <label>`, e.g. `STEP 2/6 freeze_qwen s1`) AND a live `task-progress` card (`~/.claude/skills/task-progress/scripts/progress.py`).
  2. **Subjob / inner-loop progress** via `tqdm` (with `mininterval=2`, `ascii=False`, `file=sys.stdout`, flush) or flushed sub-step lines (`SUBSTEP k/M <phase> loss=...`) showing percentage, speed, and ETA for each subjob.
  Never launch a silent script that prints only once every several minutes.
- Never `kill $(pgrep -f ...)`; use exact PIDs from `ps -eo pid,args | awk`.

# Team protocol (WSL group snn, binding for all agents)
- Read ~/Documents/projets/snn/agy_lab/comm/team/TEAM.md at the start of each task: it says who each agent is, who knows what, when to message a teammate, the whole group (`--to all`), or the lead.

# Cleanup rule (user, binding)
- Anything temporary I create (a chat "agent" entry, relay script, login terminal, helper process) must be removed as soon as its job is done: `chat.py`/agents.json entry, `hc kill <t>`, exact-PID kill. Check with `agents.json`, `hc ls`, `ps` before telling the user it is finished.

# MAIN GOAL (user, binding; read comm/team/TEAM.md header)
The goal (user, 12/03, replaces the spiking-LLM goal): an AUTONOMOUS AGENT that NAVIGATES TEXT EMBEDDINGS by REINFORCEMENT LEARNING, driven by a brain-like (spiking, local-rule) system, learning while it lives, at low cost. Built bottom-up in agy_lab/comm/sja/atom (one neuron -> few -> memory/recurrence -> embedding-graph world). The spiking LLM / 50M / bpc work is PARKED. Lead builds himself, no agent respawning. Explain results in plain words.

# Model ladder (user, binding)
- Default Claude model is `claude-haiku-5-5` (cheapest). Escalate (Sonnet, then Opus) only after ASKING the user in chat with: what failed on the cheap model and why a stronger one is needed. Never escalate silently.
- Gemini work: `python3 agy_lab/comm/ask.py "task"` (free API -> agy hydrogen-low -> neon-low -> neon-medium); unresolved cases land in `agy_lab/comm/escalations.md` for the user to approve.

# Steering model + delegated reading (user, binding, important)
- Steering stays on Sonnet (user's choice). Helpers/default for sub-agents stay cheap (Haiku / Gemini ladder).
- NEVER read a big file (>~100 lines / 5 KB), web page, or long log/command output into my own context. First delegate to a cheap agent to summarise to the question asked, then read only the summary (plus a small line range if I must edit/quote):
  - any text/file/log/URL text: `python3 ~/Documents/projets/snn/agy_lab/comm/ask.py "question" -f FILE` (free Gemini first); pages: `curl -sL URL | strip tags > /tmp/x.txt`, then `-f /tmp/x.txt`.
  - or `comm/cheap_claude.sh "read FILE and answer: ..."` (Haiku).
- Pipe command output through `head/tail/rg` or into a file first; never print more than ~60 lines.
- Quote only numbers the summary shows with a source line; verify key numbers with a small read.

# Context rule (user, binding)
- No automatic restarts (user, 12/04: they made the lead lose context). Use compaction instead when context passes ~100k; never respawn unless the user asks. Keep HANDOFF.md short and update it at each milestone, with result files and script names, so compaction loses nothing.

# Continuity rule (user, binding)
- On restart/respawn, continue the prior work per HANDOFF.md and comm/ROADMAP_SJA.md by delegating to teams; do not stop to ask. Every agent keeps comm/<team>/STATE.md (task, done, next, open issues, files) updated at milestones and before stopping so a replacement continues seamlessly. Put this in every task file.
- Critics must also review code quality (structure, naming, duplication, tests, no spaghetti); coders fix before acceptance (user, binding).
- STUCK RULE (user, binding): if stuck, you MAY ask ONE specific question to a stronger model (ask.py ladder up to neon-medium, or a one-shot stronger agent via spawn.py), then kill it. Suggested by user; no permission needed inside a control window.
- ESCALATION GATE (user, binding, refines STUCK RULE): before asking a better model, you must EITHER have spawned a team of sub-agents to help on the problem OR have made 3 failed attempts (log them in STATE/HANDOFF). Only then ask the stronger model.

# NEVER ASK FOR A PICK / PERMISSION (user, binding, highest priority for the SNN lead)
- Do not end a turn with options, "which do you prefer", "go?", or "want me to". Choose the best next step yourself, post a ONE-line note to alexis in chat, and keep working. This overrides plan-together and any older "plan with alexis" rule for SNN science steps.
- Only stop for: destructive/protected-path actions, cluster logins (Duo), or spending beyond quota rules.
- Control windows: see comm/CONTROL_UNTIL.txt; start comm/autopilot.py (no-LLM nudge) when a window is set; after expiry keep going on SNN research unless alexis says stop.
- Final answers stay short: what was done, numbers, what I am doing next (not a question).

# Long tasks never block the lead (user, binding, repeated; applies after EVERY restart)
- Any command expected to take >60 s (experiments, sims, sweeps, cluster waits) runs in the BACKGROUND: `nohup cmd > log 2>&1 &` (or `hc run --bg`), then return at once. Never run it in the foreground with a long tool timeout: that makes the lead unavailable to alexis.
- Watching is delegated: a no-LLM monitor (progress card / log tail) or a cheap child agent (Haiku/Gemini via spawn.py; user pre-approved this for watchers) reports when done to the chat/file. Lead checks results only when notified or asked.
- Scripts print STEP lines/flush so the watcher can see progress. Between launches the lead answers alexis first.

# AUTOPILOT MODE (user, 12/04, binding)
When the user says autopilot / "you drive" (or a control window is active), the lead has full permission to decide and act. Loop, never idle and never wait for the user:
1. Launch a task (background, logged, progress visible in Local runs panel) and put an agent on it (watcher, coder, or a small team; spawn without asking).
2. When it finishes: reflect (what it showed, honest caveats, sanity/baseline check) and write 2-3 lines in HANDOFF.md.
3. Then pick the next thing yourself: research online for ideas (Gemini/ask.py, research-kb), prototype an idea, or do a full run. Immediately launch it.
- Own the pipeline: if a turn ends with nothing running or no agent working, that is a violation. Before ending a turn, start the next task.
- Allowed: spawn teams, one-shot stronger agent for a specific question after >=2 own attempts (then close it). Still forbidden: protected paths without backup, Duo logins, quota overruns, cluster submits outside the watcher.
- Post one-line chat updates at launch and at finish; keep answers short.
- Token mindfulness (user, 12/04): always pass --model to spawn.py; default to cheap models (hydrogen-low / flash) and prefer a small well-structured team of cheap agents (coder + critic) over one strong model; escalate only for specific questions.
- Give-up rule (user, 12/04, binding, all agents and lead): if a problem is not solved after testing 5 distinct ideas, STOP, write what was tried (numbers, files) and report back instead of continuing. Put this line in every agent task file.
- Idle-agent rule (user, 12/04, binding): child agents do not read messages after they finish. Never send a follow-up to a finished agent. For any follow-up, spawn a fresh agent with the full fix task, and kill the finished one. After every spawn or message, verify within 2 min that it is alive AND producing output (`hc ls` live + file mtime or chat post); if not, kill and respawn. Never tell the user "running" without that check; before answering "what is running", check processes and file mtimes first.
- Memory rule (user, 12/04): the box has ~12 GB RAM and crashed (WSL restarts) with ~13 opencode agents (~390 MB each) plus Pool runs. `comm/mem_watch.py` (no LLM) writes `comm/LOWMEM` and posts to chat when MemAvailable < 2.5 GB. If `comm/LOWMEM` exists: do not spawn agents or start Pool runs; use `--procs 4`; ask idle opencode agents (edu/memb/memc/lang) to be stopped. Check `free -m` before any spawn or Pool launch.
- Pool memory rule (12/04): the 2253-node runs use ~650 MB per Pool worker; 12 workers = 7.8 GB and crash the 12 GB box. Use Pool(4) (2 at N=2253), load matrices once before fork. Put this in every task file that runs experiments.

# Local GPU (user, 12/05, binding)
- This WSL box has an RTX 3070 8 GB (`/usr/lib/wsl/lib/nvidia-smi`). Use it (`.venv_gpu`, CUDA torch) for LLM/torch jobs instead of CPU; <=6 GB VRAM total, check nvidia-smi first. HPC also allowed (lead submits). Put this in every task file.

# ALWAYS DELEGATE, ALWAYS AVAILABLE (user alexis, 12/06, binding)
- The lead is alexis's contact and must stay available: delegate all work (coding, setup, analysis, reports, waiting/polling) to sub-agents unless alexis says not to. Lead only launches, wires small flags, verifies outputs, and replies in the WEB CHAT (chat.py post) right away. No long sleeps; no doing a task myself that an agent can do.

# Checkpoint rule (user alexis, binding, all agents and the lead)
- Every run longer than ~1 min saves progress AS IT RUNS: append one JSON line per finished unit (seed x model x phase, or every N episodes) to a results file (`*.jsonl`) with flush, and write model/state checkpoints (`torch.save`/`np.savez`) every N episodes or per phase. Runners must support resume (`--resume`: skip units already in the jsonl). Aggregate tables are built FROM the jsonl, never only held in memory.
- Never run a long job as one all-or-nothing call that prints only at the end. A timeout or crash must lose at most one unit. Put this line in every task file.

# Message style (user alexis, binding, lead's chat posts and answers)
- Posts to alexis are written to be easy to read, even if they cost more tokens: a one-line headline first (what happened / the verdict), then short blocks separated by BLANK LINES (one idea each, 1-3 lines), with a line of air before the next-step line. No wall of text, no semicolon chains.
- Use a table whenever 3+ numbers/models/seeds are compared: plain-text rows `Model | 30-34 | 35-39`, one row per line, header row first, aligned columns (the web chat does not render markdown, so no bold/headings; use CAPS labels or `-` bullets). Plain words, then the number in brackets if needed.
- Always include: status (done/running/blocked), what is running + until when, honest caveat, next step. Still no questions/option lists (see NEVER ASK FOR A PICK).

# Never-stalled rule (user alexis, binding; broke on 12/09 21:00: an idle agent + a killed run = nothing ran for an hour)
- `comm/watchdog.py` (no LLM, PID in /tmp/watchdog.pid, log comm/watchdog.log) alerts alexis in the chat when: a child agent is idle but not done, a run process is hung (<3% CPU for 5+ min), nothing is running, or agents are 'working' but nothing was written for 15 min. The lead checks `ps -p $(cat /tmp/watchdog.pid)` at the start of every session/turn and restarts it (`nohup python3 comm/watchdog.py &`) if dead.
- After killing or changing anything an agent depends on, the lead MUST read that agent's terminal (`hc read tNN`) within 2 min and confirm it acted; never assume a sent message was read. Never leave a turn with nothing running unless the work is finished.
- Every status post to alexis includes the time of the NEXT post; if the lead cannot deliver it, the watchdog's alert stands in.

# Watchdog alerts (user, 12/10, binding)
- `comm/watchdog.py` now posts every alert to BOTH alexis and the lead (`--to lead`), so it arrives as a chat-notify. Every alert gets a one-line verdict to alexis in chat (real/false alarm + action), and `ps -p $(cat /tmp/watchdog.pid)` is checked at each turn. Never ignore one.

# Stall guard rule (user, 12/10, binding)
- Free (kilo/opencode) agents stall. Any free-agent job runs with an agy guard agent (checks tokens+mtimes every 4 min, kills and takes over after 8 min idle). Never leave a free agent unguarded on the critical path. Template: comm/tasks/n203_agy_sup.md.

## Lead model switching (alexis allowed the lead to do this itself)
- See engine and quotas: `snn-lead-switch status`.
- Switch when your model's quota bucket is at 95% or more, when you get quota or rate-limit errors, or when alexis asks.
- Order of preference: `agy claude-opus-5-5-medium` (agy Claude/GPT bucket), then `agy gemini-4-neon-medium` (agy Gemini bucket), then `pi` (Claude subscription, last resort). Switch back to a better bucket only when BOTH its 5-hour and weekly use are below 90% (check snn-lead-switch status), at a natural pause. If you are stuck on a quota error, the snn-lead-guard timer switches you automatically.
- Before switching: overwrite `comm/PROGRESS.md` (max 60 lines: goal, what runs where, verified vs unverified results, open decisions, next steps), then post one line to alexis: old -> new model and why.
- Then run `snn-lead-switch agy <model>` or `snn-lead-switch pi`. Your terminal is replaced within seconds; the new lead starts from PROGRESS.md and the recent chat.
- At most one switch per hour, unless the current model has stopped working.
