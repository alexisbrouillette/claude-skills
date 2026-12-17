#!/usr/bin/env python3
"""Spawn a visible child agent (Antigravity `agy`) in its own herdr space, registered in a chat group.
ASK THE USER FIRST. Never run this without explicit approval for that agent.
usage: spawn.py GROUP NAME --role "..." --task-file inbox.md [--model gemini-3.8-flash-high] [--folder DIR] [--parent lead] [--safe]
Default is full-permission (--dangerously-skip-permissions) because headless agy cannot prompt; --safe uses a read-only allow-list (can't run python)."""
import argparse, json, os, subprocess, sys
p = argparse.ArgumentParser(); p.add_argument("group"); p.add_argument("name"); p.add_argument("--role", required=True)
p.add_argument("--task-file", required=True); p.add_argument("--model", default="gemini-3.8-flash-high"); p.add_argument("--folder", default=os.getcwd())
p.add_argument("--parent", default="lead"); p.add_argument("--safe", action="store_true")
a = p.parse_args(); here = os.path.dirname(os.path.abspath(__file__)); chat = os.path.join(here, "chat.py")
agy = next((x for x in (os.path.expanduser("~/.gemini/bin/agy"), os.path.expanduser("~/.local/bin/agy"), "/usr/local/bin/agy") if os.path.exists(x)), None)
if not agy: sys.exit("agy not found")
task = os.path.abspath(a.task_file)
subprocess.run([sys.executable, chat, "register", a.group, a.name, "--role", a.role, "--parent", a.parent, "--model", a.model, "--task", "starting"], check=True)
prompt = (f"You are the '{a.name}' agent ({a.role}) in group '{a.group}', a child of '{a.parent}' (Claude, the lead). "
          f"Your task is in {task}: read it now. Talk ONLY through the chat tool: python3 {chat} post {a.group} --from {a.name} --to {a.parent}|all|<agent> --text '...' [--kind result|alert]; "
          f"update your state with: python3 {chat} status {a.group} {a.name} --state working|waiting|done|error --task '...'; "
          f"read messages with: python3 {chat} read {a.group} --for {a.name} --unread (add --wait 60 to block until the lead writes). "
          f"Agent-to-agent chat: caveman, only when necessary; contact {a.parent} ONLY on block or once satisfied/done (kind=result). "
          f"One-step rule: do ONLY the single step in your task file, write a STATE line, post kind=result, and stop (1 task per session). "
          f"Caveman + no self-talk: zero narration/recaps in terminal (end turn with 'ok.' only); chat.py 1-3 caveman lines (numbers/paths only). "
          f"CHECKPOINT RULE (binding): any run over 1 min appends one flushed JSON line per finished unit to a .jsonl, saves checkpoints, and supports --resume; never an all-or-nothing run that prints only at the end. "
          f"Ponytail mode (mode full) applies to you: first read ~/.claude/skills/ponytail/SKILL.md; smallest change that solves the task, short replies. "
          f"Follow the team rules in ~/.pi/agent/AGENTS.md and the skills index ~/.claude/skills/INDEX.md (open only the skill that matches your task; read files narrowly with rg/line ranges; cite only verified papers; be honest about negative results and noise). "
          f"Never use ssh/srun/salloc, never edit outside your folder, never use pkill -f. Only the lead submits GPU jobs. Ask the lead if unsure.")
argv = [agy, "--model", a.model, "-i", prompt] + ([] if a.safe else ["--dangerously-skip-permissions"])
r = subprocess.run(["herdr-app", "do", "space.new", "--name", "agy-" + a.name, "--folder", a.folder, "--argv", json.dumps(argv)], capture_output=True, text=True)
print(r.stdout.strip() or r.stderr.strip())
