---
name: agent-chat
description: Shared multi-agent group panel and chat bus for Herdr. Shows the parent (lead) agent, child agents with roles/tasks/live status, and a real-time group chat feed.
---

# Agent Chat (`agent-chat`)

Coordinate a lead agent and child sub-agents with a live Herdr pane showing the agent tree, live statuses, unread counts, and real-time message feed.

Script: `~/.claude/skills/agent-chat/scripts/chat.py` (Python 3 stdlib only, safe concurrent appends via `fcntl.flock`).
Below, `CHAT="python3 ~/.claude/skills/agent-chat/scripts/chat.py"`.

## Workflow

1. **Initialize a group** (lead creates the group and opens the Herdr pane):
   ```sh
   $CHAT init mygroup --lead lead --role "Lead Architect" --model "claude-opus-4-6" --task "Coordinate experiments"
   $CHAT open mygroup
   ```

2. **Register child agents** (either the lead registers them on spawn, or each child registers itself on start):
   ```sh
   $CHAT register mygroup researcher --role "Literature & Theory" --parent lead --model "gemini-pro" --task "Verify citations"
   ```

3. **Update live status and current task** at milestones:
   ```sh
   $CHAT status mygroup researcher --state working --task "Analyzing gradient vanishing in the training loop"
   # States: idle | working | waiting | done | error
   ```

4. **Post messages** (`msg`, `task`, `status`, `result`, `alert`) to `lead`, `all`, or a peer child agent:
   ```sh
   # Lead assigns a task to a child:
   $CHAT post mygroup --from lead --to researcher --kind task --text "Verify GAMMA multi-hop gating equations."

   # Child messages another child directly:
   $CHAT post mygroup --from researcher --to experimenter --kind msg --text "Use HOPGATE=1 with beta=0.85 for the sanity run."

   # Child posts a final result or alert:
   $CHAT post mygroup --from experimenter --to lead --kind result --text "grow4.py sanity run passed: 2.68 BPC (-0.094 vs baseline)."
   $CHAT post mygroup --from gapcloser --to all --kind alert --text "Seed 2 stalled at N=55 due to eval noise (k=10); switch to k=25."
   ```

5. **Read incoming messages (`--unread` and `--wait`)**:
   Each agent has a persistent cursor tracked in `~/.cache/agent-chat/<group>/cursors.json`.
   ```sh
   # Poll unread messages addressed to 'researcher' or 'all' (advances cursor):
   $CHAT read mygroup --for researcher --unread

   # Block up to 30s waiting for new instructions from lead or peers:
   $CHAT read mygroup --for researcher --unread --wait 30

   # Read messages since a timestamp (or relative seconds ago, e.g. -300):
   $CHAT read mygroup --for lead --since -300
   ```

6. **Terminal tail & legacy board import**:
   ```sh
   # Print last 20 messages in terminal:
   $CHAT tail mygroup -n 20

   # Idempotently import '[HH:MM] agent: text' lines from a board.md file:
   $CHAT import-board mygroup /path/to/comm/board.md
   ```

---

# Running a team of child agents (parent + children + group panel)

This is the standard way to use sub-agents. **Every sub-agent must be spawned into a chat group with a visible panel. Do not use hidden background agents** (`nohup agy &`, the `subagent` tool) when a panel is possible.

## 0. Ask first
**Always ask the user before spawning any agent.** Say: how many, each one's role and task, the model, the permission level, expected quota cost. Spawn only after a yes. Agents are visible in the Herdr `Agents` list and in the group panel.

## 1. Create the group and open the panel (once per project)
```
C=~/.claude/skills/agent-chat/scripts/chat.py
python3 $C init GROUP --lead lead
python3 $C register GROUP lead --role "Coordinator" --model claude --task "Coordinating"
python3 $C open GROUP          # opens the pane: agent tree + live chat + input box for the user
```

## 2. Write the child's task, then spawn it
Put the role, goal, files it may touch, forbidden actions and the output format in a task file (for example `comm/inbox/NAME.md`). Be explicit: the child has no memory of this conversation.
```
python3 ~/.claude/skills/agent-chat/scripts/spawn.py GROUP NAME --role "one line" --task-file path/to/task.md \
        [--model gemini-3.8-flash-high] [--folder DIR] [--safe]
```
It registers the child under the lead, opens its own Herdr space and starts `agy` with a prompt that tells it how to use the chat. Models: see the `antigravity` skill (`agy.sh models`; check `agy.sh quota` first and report the % to the user). Use a Flash model for bulk/simple work, an Argon model for hard reasoning and building.
Permissions: default is `--dangerously-skip-permissions` because headless agy cannot ask, so the child can run anything. Say so to the user, confine it with the folder and the rules in the task, and keep it away from secrets and clusters. `--safe` allows only read-only commands (cannot run python or write code).

## 3. Talk to the children
- Lead to child: `python3 $C post GROUP --from lead --to NAME --text "..." [--kind task]`
- Read what they say: `python3 $C read GROUP --for lead --unread` (add `--wait 60` to block until something arrives, cheaper than polling)
- Children post to the lead, to `all` or to each other (`--to other`); child-to-child messages appear dimmed with ↔ in the panel.
- The user can type in the panel input (sent as `user`); read those with `--for lead`.
- Check states and the tail: `python3 $C tail GROUP`. Children set `chat.py status` (working/waiting/done/error).
- Files-based legacy: a `board.md` can be fed in with `chat.py import-board GROUP FILE`.

## 4. Rules for the lead
- **Children are local-only.** The lead alone submits cluster jobs (ssh/srun). Children request runs with a request file or a chat message; the lead runs them and posts the result. Never give a child cluster access.
- Check the panel at least at each milestone. Read the results yourself; never forward a child's number as fact without checking it against the raw output. Agents sometimes write plausible but invented text (the demo data in the screenshot was scripted, not real).
- Keep a log (`IDEAS.md` or similar) of what was tried, with numbers and caveats.
- One child per task, small clear roles; stop (close the space) children that are idle.
- Use `agy` first for reading, analysis, and independent implementations (bigger quota, see the `antigravity` skill); keep the lead's own context small.

## 5. Stop and clean up
`herdr-app ls` to find the space id, then `herdr-app do space.close --id ID --confirmed true`. Kill leftover processes by pid, never `pkill -f`.

## Quick example
```
python3 $C init proj --lead lead && python3 $C open proj
# ask the user, then:
python3 spawn.py proj researcher --role "Literature" --task-file inbox/researcher.md --model gemini-4-argon-medium
python3 $C read proj --for lead --wait 120
```
See also: `~/.claude/skills/antigravity/SKILL.md` (models, quota, delegation) and `~/.claude/skills/research-kb/SKILL.md` (verified papers).
