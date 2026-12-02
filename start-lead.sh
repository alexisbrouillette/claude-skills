#!/usr/bin/env bash
# Spawn the lead agent (pi) in a visible Herdr terminal and start the guided tour. Usage: ./start-lead.sh [project_dir]
set -eu
D="$(cd "$(dirname "$0")" && pwd)"; P="${1:-$PWD}"
command -v hc >/dev/null || { echo "hc (Herdr) not found: run ./install.sh first"; exit 1; }
hc run --name lead --cwd "$P" pi "You are the lead agent for this project ($P). Read $D/INDEX.md and $D/TOUR.md, then greet the user in one line and walk them through every stop of the tour, one at a time, waiting for their go after each."
