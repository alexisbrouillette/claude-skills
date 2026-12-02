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
- Never `kill $(pgrep -f ...)`; use exact PIDs from `ps -eo pid,args | awk`.

# Team protocol (WSL group snn, binding for all agents)
- Read ~/Documents/projets/snn/agy_lab/comm/team/TEAM.md at the start of each task: it says who each agent is, who knows what, when to message a teammate, the whole group (`--to all`), or the lead.

# Cleanup rule (user, binding)
- Anything temporary I create (a chat "agent" entry, relay script, login terminal, helper process) must be removed as soon as its job is done: `chat.py`/agents.json entry, `hc kill <t>`, exact-PID kill. Check with `agents.json`, `hc ls`, `ps` before telling the user it is finished.

# MAIN GOAL (user, binding; read comm/team/TEAM.md header)
The goal of the whole project is the first LEARNING AUTONOMOUS AGENT: brain-like, keeps learning while it lives (online/continual), acts autonomously, remembers, reflects, at low real cost. Current LLMs cannot do this efficiently. bpc/benchmarks are instruments, not goals. Judge every idea by that.
