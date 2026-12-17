#!/usr/bin/env python3
"""Spawn a visible child agent running `pi` on a GitHub Copilot model, in its own herdr space, registered in an agent-chat group.
ASK THE USER FIRST. usage: spawn_copilot.py GROUP NAME --role "..." --task-file inbox.md [--model gpt-5.4-nano] [--folder DIR] [--parent lead] [--safe]
--safe = read-only tools (read,grep,find,ls); default = full pi tools (bash/edit/write), so confine via folder + task rules."""
import argparse, json, os, subprocess, sys
p = argparse.ArgumentParser(); p.add_argument("group"); p.add_argument("name"); p.add_argument("--role", required=True)
p.add_argument("--task-file", required=True); p.add_argument("--model", default="gpt-5.4-nano"); p.add_argument("--folder", default=os.getcwd())
p.add_argument("--parent", default="lead"); p.add_argument("--safe", action="store_true")
a = p.parse_args()
chat = os.path.expanduser("~/.claude/skills/agent-chat/scripts/chat.py")
task = os.path.abspath(a.task_file)
subprocess.run([sys.executable, chat, "register", a.group, a.name, "--role", a.role, "--parent", a.parent, "--model", "copilot/" + a.model, "--task", "starting"], check=True)
prompt = (f"You are the '{a.name}' agent ({a.role}) in group '{a.group}', a child of '{a.parent}' (the lead). Your task is in {task}: read it now. "
          f"Talk ONLY through: python3 {chat} post {a.group} --from {a.name} --to {a.parent}|all|<agent> --text '...' [--kind result|alert]; "
          f"state: python3 {chat} status {a.group} {a.name} --state working|waiting|done|error --task '...'; "
          f"read: python3 {chat} read {a.group} --for {a.name} --unread (--wait 60 to block). Agent-to-agent chat: caveman, only when necessary; contact {a.parent} ONLY on block or once satisfied/done (kind=result). "
          f"One-step rule: do ONLY the single step in your task file, write a STATE line, post kind=result, and stop (1 task per session). "
          f"Caveman + no self-talk: zero narration/recaps in terminal (end turn with 'ok.' only); chat.py 1-3 caveman lines (numbers/paths only). "
          f"Follow ~/.pi/agent/AGENTS.md (save quota, never poll, pipe stdout <30 lines, read narrowly <100 lines/5 KB, protected paths: never touch ~/.config/herdr-app or ~/.claude/skills; no rm -rf, git reset --hard, git clean). "
          f"Read narrowly, be honest about failures, never invent numbers. No ssh/srun/salloc, no edits outside your folder, never pkill -f. Ask the lead if unsure. Do not do more than the task asks.")
argv = ["pi", "--provider", "github-copilot", "--model", a.model, "--name", a.name] + (["--tools", "read,grep,find,ls"] if a.safe else []) + [prompt]
r = subprocess.run(["herdr-app", "do", "space.new", "--name", "copilot-" + a.name, "--folder", a.folder, "--argv", json.dumps(argv)], capture_output=True, text=True)
print(r.stdout.strip() or r.stderr.strip())
