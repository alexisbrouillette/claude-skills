---
name: team-manager
description: For team leaders in the snn arena (lang, mem): list, spawn, kill and respawn your team's agents (max 6 live per team, Copilot gpt-4.1 / gpt-5.4-nano, or free opencode hy4-flash-free / beam-free via ocagent.sh). Use when an agent exited, you need a different role, or you want to replace an agent.
---
# team-manager (leaders only)
Tool: `python3 ~/Documents/projets/snn/agy_lab/comm/teams/team.py <cmd> <team> [name] ...` (no LLM, no quota).
- `ls TEAM`: who is live.
- `spawn TEAM TEAM-word --role "..." --task "what to do" [--model gpt-4.1|gpt-5.4-nano|hy4-flash-free|beam-free]`: new agent (name must be TEAM-<word>). The task is written to `comm/teams/TEAM/notes/inbox_<word>.md`; the agent reads CONTEXT.md and then loops on chat. Max 6 live agents per team (the leader counts). Change a role by `kill` then `spawn` with the same word and a new task.
- `kill TEAM NAME`: close it.
- `respawn TEAM [NAME]`: restart every dead agent that has an inbox file (or just NAME).
- A background `keepalive` already respawns dead agents that have unread chat messages, so assign work by chat and they come back.
Rules: Gemini/neon agents are spawned only by the lead (quota). Agents are free but each tool call costs time: give narrow tasks, say which files, say the pass bar. Never exceed 6; kill idle agents you do not need. Local runs only through `comm/teams/lrun.sh`.

## For the LEAD (Claude) running teams: lessons that cost us hours (read before spawning)
1. `agy`/`herdr-app`: `herdr-app` is not on PATH in WSL; use `comm/teams/bin/herdr-app` (shim over `hc run`) via `team.py`. `agy` binary: `~/.gemini/bin/agy` (list models: `agy models`; cheap: gemini-4-neon-low/medium). Put `~/.pi/agent/bin` first on PATH for pi.
2. Agents spawned before work exists EXIT. Always put in the inbox: "do not exit when idle; loop chat.py read --wait 60", and spawn them AFTER the leader has posted tasks. `keepalive` respawns dead agents that have unread messages.
3. Leaders (Gemini, interactive) stop looping and sit idle after a milestone. `comm/teams/nudge.py` (no LLM) nudges any team with no pending job and no new file for 20 min. Keep it running; also after each result post an explicit next-round order to the leader and `hc send` it.
4. Compare like with like: give every team the SAME reference arm (here: story-reading start `ic`, cluster narval) or their numbers are not comparable. Pin checkpoint-dependent runs with `"cluster":"narval"`.
5. Local safety: all local commands via `comm/teams/lrun.sh` (3 cores, 4 GB, nice, timeout). PC has 7 GB RAM.
6. The request runner (`queue_watch.py`) must be running (check `ps`), paths via 3x dirname; it picks the fastest cluster; verify a job id appears in `comm/teams/state.json` after a request is written.
7. Never `pkill -f` (it kills your own shell). Kill exact PIDs from `ps -eo pid,args | awk`.
8. Check the teams quickly after each milestone and answer the user with the state; the user asks "why nothing is running" when I forget.

Rate limit: Copilot gives 429 when ~12 agents run at once. Spread load: use --model hy4-flash-free (opencode, separate limit; runs as a loop agent, one oc call per round, may return empty) for coders/readers; keep <=6 Copilot agents live in total.
