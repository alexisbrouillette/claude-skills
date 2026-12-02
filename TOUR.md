# Guided tour (the lead agent runs this with the user, one stop at a time)

Rules: short answers, ask before each stop ("ready?"), never run state-changing commands without `plan-together`,
never handle secrets. After each stop, wait for the user. Skip stops for tools that are not installed.

1. **Rules and skills**: read `INDEX.md`, explain in 5 lines which skill does what and the always-on rules (`efficiency/AGENTS.md`: cheap reads, ask before spawning agents, protected paths).
2. **Plan together**: show a plan for a tiny fake task and wait for approval.
3. **Progress cards**: run `python3 task-progress/scripts/progress.py demo`; explain how long runs get a card.
4. **Delegation**: `antigravity` (cheap model reads big files: `agy_read.py FILE --ask "..."`, quota check first).
5. **Research KB**: `research-kb` (verified citations, `kb.py read URL --ask`), open the Knowledge pane in Herdr.
6. **Agent chat**: `agent-chat/scripts/chat.py` group chat and panel; spawn one harmless child agent (ask first), post a message, then retire it (cleanup rule).
7. **Copilot agents** (if available): `copilot-agents`, same demo, ask first.
8. **Usage window**: open the `herdr-usage` mod and read the limits.
9. **PR review** (if `gh` works): explain `pr-review`, no real PR needed.
10. **Remote machines**: `hc machine add user@host` (user does MFA), Slurm cards via `task-progress/scripts/slurm_watch.py`.
11. **Web client**: if Tailscale is set up, show the dashboard from the phone.
12. Finish: summarize, list what is not set up yet, ask what the first real project is.
