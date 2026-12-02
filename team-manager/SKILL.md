---
name: team-manager
description: For team leaders in the snn arena (lang, mem): list, spawn, kill and respawn your team's agents (max 6 live per team, Copilot gpt-4.1 / gpt-5.4-nano only). Use when an agent exited, you need a different role, or you want to replace an agent.
---
# team-manager (leaders only)
Tool: `python3 ~/Documents/projets/snn/agy_lab/comm/teams/team.py <cmd> <team> [name] ...` (no LLM, no quota).
- `ls TEAM`: who is live.
- `spawn TEAM TEAM-word --role "..." --task "what to do" [--model gpt-4.1|gpt-5.4-nano]`: new agent (name must be TEAM-<word>). The task is written to `comm/teams/TEAM/notes/inbox_<word>.md`; the agent reads CONTEXT.md and then loops on chat. Max 6 live agents per team (the leader counts). Change a role by `kill` then `spawn` with the same word and a new task.
- `kill TEAM NAME`: close it.
- `respawn TEAM [NAME]`: restart every dead agent that has an inbox file (or just NAME).
- A background `keepalive` already respawns dead agents that have unread chat messages, so assign work by chat and they come back.
Rules: Gemini/neon agents are spawned only by the lead (quota). Agents are free but each tool call costs time: give narrow tasks, say which files, say the pass bar. Never exceed 6; kill idle agents you do not need. Local runs only through `comm/teams/lrun.sh`.
