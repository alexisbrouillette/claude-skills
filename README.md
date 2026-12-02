# Claude Code personal skills

Personal skills shared across machines. Tested on Linux only.

## Setup from scratch

1. **pi** (the agent; needs Node 22.19+, the installer offers to install it):
   `curl -fsSL https://pi.dev/install.sh | sh`, then run `pi` once and sign in to a model provider
   (`pi --no-browser` gives a device-code sign-in for SSH sessions).
2. **Herdr** (`herdr-app` and `hc`, the panes and remote machines): install it from wherever you got it
   (TODO: add the download link here). Check with `hc --version` and `herdr-app --version`.
3. **Skills** (needs read access to this repo):

       git clone https://github.com/<your-account>/claude-skills ~/.claude/skills
       mkdir -p ~/.pi/agent && ln -sf ~/.claude/skills/efficiency/AGENTS.md ~/.pi/agent/AGENTS.md

   Pull to update. `synced/` is managed by claude.ai and is git-ignored.
4. **Optional tools**, only for the skills that use them:

   | Skill / feature | Needs |
   |---|---|
   | `antigravity` | the `agy` CLI, signed in (run `agy` once interactively) |
   | `pr-review` | `gh` logged in (`gh auth login`), `git`, a browser (`xdg-open`) |
   | `herdr-usage`, `research-kb` panes | run each skill's `install.sh` |
   | Remote machines and Slurm cards | `hc machine add user@host` (a person types the login/MFA once) |
   | `task-progress` in Herdr | nothing: the pane installs itself the first time a task opens it |

5. **Check**: start `pi` and ask "which skills do you have?". Try `python3 ~/.claude/skills/task-progress/scripts/progress.py demo`.

- `antigravity/` : delegate parallel work to the Antigravity CLI (`agy`), quota-checked. Headless runs use a session-only read-only command allow-list (anything else is denied and I ask you). `agy.sh watch` shows live steps in the shared progress pane.
- `pr-review/` : review a PR; the diff review goes to `agy`, visual PRs are opened on the local server in your browser with a "what to verify" checklist.
- `task-progress/` : one shared Herdr pane with a card per task (step line, log; a bar only when a real percentage exists). `scripts/slurm_watch.py` shows Slurm jobs of a remote machine (reads tqdm progress from job logs); `scripts/hc_watch.py` shows any `hc` terminal. Plain terminal fallback outside Herdr.
- `plan-together/` : show a short plan (steps, skills/agents, risks) and work in small steps with the user.
- `herdr-usage/` : Herdr window showing Claude Code and Antigravity usage limits. Run `herdr-usage/install.sh`, then `herdr-app do mod.open '{"name":"usage"}'` (again closes it). For an always-visible sidebar version, add a block `{"type":"block","size":{"px":275},"content":{"mod":"usage","props":{"compact":true}}}` to a cloned layout.
- `research-kb/` : cite real papers/blog posts, keep a verified knowledge base (`~/.research-kb`); long articles are read by Antigravity's cheap Flash model with quote-checked output. Browse it in Herdr: run `research-kb/install.sh`, then `herdr-app do mod.open '{"name":"knowledge"}'`.
- `research-kb/herdr-button/` : sidebar button (with source count) that opens the Knowledge base window; add a block `{"id":"kb-button","type":"block","size":{"px":34},"content":{"mod":"kb-button"}}` to a cloned layout.
- `antigravity/scripts/agy_read.py` : have the cheap Flash model read big files/logs/notebooks (quote-checked) instead of Claude.
- `INDEX.md` : one-screen table of when to use which skill.
- `efficiency/AGENTS.md` : always-on rules to keep usage low. Link it: `ln -sf ~/.claude/skills/efficiency/AGENTS.md ~/.pi/agent/AGENTS.md`.

## Maintenance
Skills tell Claude to ask permission, fix any bug it hits (notably on Windows/macOS, where they are untested),
and push the fix here. Requires write access to this repo; otherwise Claude proposes a PR.

## Also included
- `web-ui/` - stdlib web app (mission control: agent chat, village, status). `python3 web-ui/web_ui.py`, binds 127.0.0.1:8788, token auto-generated on first run. Edit `PROJECT_DIR` placeholder (`--REPLACE-WITH-YOUR-PROJECT-DIR--`) for the pi sessions path.
- `herdr-config/` - Herdr mods (agent-chat mod lives in `agent-chat/herdr/`), themes, a layout. Copy into `~/.config/herdr-app/`.
- `efficiency/AGENTS.md` - general agent rules; copy to `~/.pi/agent/AGENTS.md` or your project.
- Cluster names appear only as the placeholder `mycluster`; adapt.

## For the agent (read this first if you are the assistant setting this up)

Structure: each folder is one skill (`SKILL.md` = when/how; `scripts/` = tools). `INDEX.md` says which skill to open;
never open SKILL.md files speculatively. `efficiency/AGENTS.md` = always-on rules (low quota, narrow reads, ask before
spawning agents, never delete protected paths). `agent-chat/` = group chat + agent panel (`scripts/chat.py`),
`web-ui/web_ui.py` = browser dashboard, `herdr-config/` = layout/mods/themes for Herdr, `herdr-usage/` and
`research-kb/` have `install.sh` for their Herdr mods.

Steps (do them in order, tell the user at each one):
1. Run `./install.sh` from this folder. It links AGENTS.md, checks tools, installs the Herdr mods, and prints `[TODO]` lines. Install every TODO you can (not logins).
2. Authentication: only the user types logins/passwords/MFA. Never handle secrets. For each of `pi`, `agy`, `claude`, `gh`
   (those that exist): open it in a terminal pane, ask the user to complete the sign-in (browser/device code; for SSH use
   `pi --no-browser`), wait for confirmation, then verify (`agy --version`, `gh auth status`, a one-line `pi` prompt).
   Remote clusters: `hc machine add user@host`, the user answers the MFA once.
3. Check: `python3 scripts/progress.py demo` in `task-progress/`, and ask pi "which skills do you have?".
4. Start the lead: run `./start-lead.sh <project_dir>` (opens a visible Herdr terminal `lead` running pi). The lead then follows `TOUR.md` and walks the user through every functionality, one stop at a time. If the user opens a project later, run the same script again for that folder.
   (Old step: tell the user it is ready and ask what the first task is; the tour ends with that question.) Use `plan-together` before any state-changing work.
5. Web client over VPN (optional, to use the dashboard from a phone/laptop). Uses Tailscale; the user signs in, you do the rest:
   - Install: `curl -fsSL https://tailscale.com/install.sh | sh` (needs sudo; if none, ask the user to run it), then `sudo tailscale up`.
     It prints a login URL: the user opens it and signs in (same account on the phone/laptop, which also need the Tailscale app).
   - Get the IP: `tailscale ip -4`.
   - Start: `cd web-ui && WEB_UI_BIND=$(tailscale ip -4) python3 web_ui.py &` (port 8788, `WEB_UI_PORT` to change).
     Without `WEB_UI_BIND` it listens on localhost only. Never bind 0.0.0.0.
   - The access token is in `web-ui/token.txt` (auto-created, chmod 600). Give the user the link `http://<tailscale-ip>:8788/?k=<token>`; it sets a cookie. Do not paste the token anywhere else.
   - Check from the phone (Tailscale on) that the page opens.
