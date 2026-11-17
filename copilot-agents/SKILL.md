---
name: copilot-agents
description: Spawn visible child agents that run pi on GitHub Copilot models (big quota), registered in an agent-chat group. Use for bulk or simple delegated work when the user wants Copilot agents; always ask first.
---
# Copilot child agents (pi + github-copilot)

Same flow as `agent-chat` (read its SKILL.md steps 0-1 for group init/open and steps 3-5 for talking, rules, cleanup). Only the spawn command differs.

1. **Ask the user first** (how many, roles, model, permissions).
2. Write a task file (role, goal, files allowed, forbidden actions, output format). Copilot models are weaker: keep tasks small, explicit, one step at a time, with a clear "done" condition.
3. Spawn:
```
python3 ~/.claude/skills/copilot-agents/scripts/spawn_copilot.py GROUP NAME --role "one line" --task-file task.md [--model gpt-5.4-nano] [--folder DIR] [--safe]
```
   List models: `pi --list-models | grep github-copilot`. `--safe` = read-only tools (read/grep/find/ls); use it for review and analysis.
4. Always check results yourself; never forward numbers unverified.

## Guardrails (Copilot agents have broken things before)
- Confine with `--folder`; never give access to `~/.config/herdr-app`, `~/.claude/skills`, secrets or clusters (protected-paths rule in `~/.pi/agent/AGENTS.md` is injected in the prompt).
- Prefer `--safe` unless the task needs edits. Review diffs (`git diff`) before accepting.
- Stop idle children: `herdr-app ls`, then `herdr-app do space.close --id ID --confirmed true`.
