#!/usr/bin/env bash
# Bootstrap: link rules, install Herdr mods, report what is missing/unauthenticated. Safe to re-run.
set -u
D="$(cd "$(dirname "$0")" && pwd)"
ok(){ echo "[ok]   $*"; }; miss(){ echo "[TODO] $*"; }
[ "$D" = "$HOME/.claude/skills" ] || miss "clone/move this folder to ~/.claude/skills (now at $D)"
mkdir -p ~/.pi/agent
[ -e ~/.pi/agent/AGENTS.md ] || ln -s "$D/efficiency/AGENTS.md" ~/.pi/agent/AGENTS.md && ok "AGENTS.md linked"
for t in python3 git node curl; do command -v $t >/dev/null && ok $t || miss "install $t"; done
command -v pi >/dev/null && ok pi || miss "pi: curl -fsSL https://pi.dev/install.sh | sh ; then run 'pi' and sign in (pi --no-browser on SSH)"
command -v agy >/dev/null && ok agy || miss "install the Antigravity CLI 'agy', then run 'agy' once and sign in"
command -v claude >/dev/null && ok claude || miss "optional: Claude Code CLI, run 'claude' once and sign in"
command -v gh >/dev/null && ok gh || miss "optional: gh, then 'gh auth login' (pr-review)"
command -v tailscale >/dev/null && ok tailscale || miss "optional (web client over VPN): install tailscale, sudo tailscale up (user signs in)"
if command -v herdr-app >/dev/null; then
  for s in research-kb herdr-usage; do bash "$D/$s/install.sh" && ok "mod $s"; done
  mkdir -p ~/.config/herdr-app; [ -e ~/.config/herdr-app/layouts ] || cp -rn "$D/herdr-config/." ~/.config/herdr-app/ && ok "herdr-config copied (no overwrite)"
else miss "Herdr (herdr-app, hc) not found: install it, then re-run"; fi
echo "Done. Auth steps need the human: see README 'For the agent'."
