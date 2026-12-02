# General agent rules (edit to taste)

## Keep model usage low
Every turn re-reads the whole conversation, so big reads and long sessions burn quota.
- Read narrowly: `rg`/`grep -n`, then read a line range. Never read a whole large file "to be safe"; pipe big command output through `head`/`tail`/`rg`.
- Screenshots/images stay in context for the rest of the session: take one only when text cannot answer.
- Delegate big reads (>~150 lines / ~8 KB of file, log, web page, paper) to a cheaper model and read only its summary, e.g. `python3 ~/.claude/skills/antigravity/scripts/agy_read.py PATH|- --ask "question"` (`-` = stdin). Trust only quoted lines you can verify; read a small range yourself for anything you will edit or cite.
- One session per task. Suggest a fresh session when the topic changes or context passes ~100k tokens. Before restarting, write a short HANDOFF file (goal, rules, verified state, running jobs, next steps) that the new session reads first.
- Use the cheapest thing that works: grep before reading, one command with several checks instead of many small calls, short answers.

## Model ladder
- Default to the cheapest model. Escalate only after asking the user, stating what failed and why a stronger model is needed. Never escalate silently.

## Sub-agents and teams
- Ask the user before spawning any agent (how many, roles, model, permissions, quota). No hidden background agents: every child gets a visible panel (see the `agent-chat` and `copilot-agents` skills).
- Children work locally; only the parent submits remote or cluster jobs.
- Be honest about negative results and caveats; never forward unverified numbers. Result-affecting code gets an independent review before its numbers are quoted.

## Long runs
- Track progress of every long run: a live progress card (`task-progress` skill) or tqdm. Training scripts should print `STEP i/N ...` lines. Never launch a run you cannot observe.
- The lead never blocks: no `sleep` over ~30 s in a tool call, no long polling loops. Use background monitors that write to files, and answer the user first.

## Safety
- Never handle passwords or credentials. Keep secrets outside repos (e.g. `~/.secrets/`).
- Never delete, overwrite, reset or "clean up" config or skill directories without asking. Back up or commit first.
- No `rm -rf`, `git reset --hard`, `git clean`, or `chmod`/`chattr` changes outside the current project without explicit approval; state the plan first (see `plan-together`).
- Never `kill $(pgrep -f ...)`; use exact PIDs.
- Anything temporary you create (helper process, terminal, relay script, chat entry) must be removed when its job is done.

## Style
- Short, plain answers. When the user writes, post a short status line to the shared chat and update it at each step.
