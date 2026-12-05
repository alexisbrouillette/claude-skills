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

## Models usable on the edu account (tested 2025-11-17, one real call each)
- **Works:** `gpt-5.4-nano` (weak, cheap) and `gpt-4.1` (tested 12/05, replied ok; a bit better; 128K ctx). Use `--model gpt-4.1` for builders/critics when Gemini quota is out.
- **Rejected (`model_not_supported` or not available for integrator):** every Claude (fable/opus/sonnet/haiku), Gemini, other GPT (5.3-codex, 5.6-*, 6-*, 6.1-*), Grok, kimi-k3, mai-code. `pi --list-models` matches this, so trust it over `models-store.json`.
- So Copilot agents are for simple, narrow tasks only. Re-test after a plan change: `pi --no-session --no-tools -p --provider github-copilot --model ID "Reply ok"`.

## Guardrails (Copilot agents have broken things before)
- Confine with `--folder`; never give access to `~/.config/herdr-app`, `~/.claude/skills`, secrets or clusters (protected-paths rule in `~/.pi/agent/AGENTS.md` is injected in the prompt).
- Prefer `--safe` unless the task needs edits. Review diffs (`git diff`) before accepting.
- Stop idle children: `herdr-app ls`, then `herdr-app do space.close --id ID --confirmed true`.
