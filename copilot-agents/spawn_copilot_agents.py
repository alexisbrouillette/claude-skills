#!/usr/bin/env python3
"""Spawn Copilot agents via GitHub Copilot tooling.

This is a *generic scaffold* because the Copilot CLI binary is not guaranteed
present in the current environment.

Expected invocation:
  python3 spawn_copilot_agents.py --group snn --agents '[{"name":...,"task":...}]' 

The script will:
  1) check for candidate binaries (copilot-cli, github-copilot, gh copilot)
  2) error loudly if missing
  3) otherwise execute the provided command template per agent

Note: In many harnesses, the lead must still control approvals and job launches.
"""

import argparse, json, shutil, subprocess, sys, os, textwrap


def find_bin():
    # Common names (may vary by install)
    for b in ["copilot-cli", "github-copilot", "copilot"]:
        p = shutil.which(b)
        if p:
            return b, p
    return None, None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--group", required=True, help="chat group name")
    ap.add_argument("--agents", required=True, help="JSON list of agents")
    ap.add_argument("--command-template", default="copilot-cli agent {name} --task \"{task}\"", help="template")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    try:
        agents = json.loads(args.agents)
    except Exception as e:
        raise SystemExit(f"Bad --agents JSON: {e}")

    b, path = find_bin()
    if not b:
        msg = "\n".join([
            "ERROR: Copilot CLI binary not found in PATH.",
            "Tried: copilot-cli, github-copilot, copilot.",
            "Please install/auth GitHub Copilot CLI first (per your environment/docs), then rerun.",
            "Alternatively, point me to the exact command binary you use so I can wire it in." 
        ])
        print(msg, file=sys.stderr)
        sys.exit(2)

    print(f"Found Copilot binary: {b} at {path}")

    for ag in agents:
        name = ag.get("name") or ag.get("handle")
        task = ag.get("task")
        if not name or not task:
            raise SystemExit(f"Agent entry must include name and task: {ag}")

        cmd = args.command_template.format(name=name, task=task.replace('"','\\"'))
        print(f"Launching: {cmd}")
        if args.dry_run:
            continue
        subprocess.run(cmd, shell=True, check=True)

    print("Done.")


if __name__ == "__main__":
    main()
