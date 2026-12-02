#!/usr/bin/env python3
"""Usage limits for Claude Code, Antigravity, and GitHub Copilot as one JSON document (stdlib only).

  usage.py claude   -> {"ok", "plan", "rows": [{"label", "used", "resets_at"}], "error"?}
  usage.py agy      -> same shape, from `agy -p /usage` (free: a slash command, no model call)
  usage.py copilot  -> same shape, from GitHub's copilot_internal/user endpoint

`used` is percent used (0-100). `resets_at` is ISO-8601 UTC.
Claude: GET https://api.anthropic.com/api/oauth/usage with the Claude Code login in
~/.claude/.credentials.json (the same call Claude Code's /usage makes; token goes only to api.anthropic.com).
Copilot: GET https://api.github.com/copilot_internal/user with the GitHub Copilot OAuth token in
~/.pi/agent/auth.json (or ~/.config/github-copilot/{hosts,apps}.json).
"""
import json, os, re, shutil, subprocess, sys, urllib.request

def claude():
    path = os.path.expanduser("~/.claude/.credentials.json")
    try: oauth = json.load(open(path))["claudeAiOauth"]
    except Exception as e: return {"ok": False, "error": f"no Claude Code login ({e.__class__.__name__})"}
    req = urllib.request.Request("https://api.anthropic.com/api/oauth/usage", headers={
        "Authorization": "Bearer " + oauth["accessToken"], "anthropic-beta": "oauth-2025-04-20",
        "User-Agent": "claude-code/herdr-usage"})
    try: d = json.load(urllib.request.urlopen(req, timeout=15))
    except urllib.error.HTTPError as e:
        return {"ok": False, "error": "login expired: open Claude Code once to refresh it" if e.code in (401, 403) else f"HTTP {e.code}"}
    except Exception as e: return {"ok": False, "error": str(e)}
    names = {"session": "5-hour", "weekly_all": "Weekly"}
    rows = []
    for l in d.get("limits") or []:
        label = names.get(l.get("kind")) or ("Weekly " + ((l.get("scope") or {}).get("model") or {}).get("display_name", l.get("kind", "?")))
        rows.append({"label": label, "used": l.get("percent") or 0, "resets_at": l.get("resets_at")})
    if not rows:  # older shape
        for key, label in (("five_hour", "5-hour"), ("seven_day", "Weekly"), ("seven_day_opus", "Weekly Opus"), ("seven_day_sonnet", "Weekly Sonnet")):
            if d.get(key): rows.append({"label": label, "used": d[key].get("utilization") or 0, "resets_at": d[key].get("resets_at")})
    return {"ok": True, "plan": oauth.get("subscriptionType"), "rows": rows}

def agy():
    exe = shutil.which("agy") or next((p for p in (os.path.expanduser("~/.gemini/bin/agy"), os.path.expanduser("~/.local/bin/agy"), "/usr/local/bin/agy") if os.access(p, os.X_OK)), None)
    if not exe: return {"ok": False, "error": "agy not installed"}
    try: r = subprocess.run([exe, "-p", "/usage"], capture_output=True, text=True, timeout=60)
    except Exception as e: return {"ok": False, "error": str(e)}
    rows = []
    for line in r.stdout.splitlines():
        c = [x.strip() for x in line.split("\t")]
        m = re.match(r"(\d+(?:\.\d+)?)%", c[2]) if len(c) >= 4 else None
        if not m: continue
        pool, kind = c[0], c[1]
        kind = re.sub(r"\s*Limit( Remaining)?", "", kind).replace(pool, "").strip()
        rows.append({"label": f"{pool} · {kind}" if kind else pool, "used": round(100 - float(m.group(1)), 1), "resets_at": c[3]})
    # Same order as Claude: 5-hour before Weekly within each pool
    rows.sort(key=lambda r: (r["label"].split(" · ")[0], 0 if "Five Hour" in r["label"] else 1))
    if not rows: return {"ok": False, "error": (r.stderr or r.stdout).strip()[:120] or "no usage output (signed in?)"}
    return {"ok": True, "rows": rows}

def _copilot_token():
    pi_auth = os.path.expanduser("~/.pi/agent/auth.json")
    try:
        gc = json.load(open(pi_auth)).get("github-copilot") or {}
        tok = gc.get("refresh") or gc.get("access")
        if tok: return tok
    except Exception:
        pass
    for p in ("~/.config/github-copilot/hosts.json", "~/.config/github-copilot/apps.json"):
        try:
            d = json.load(open(os.path.expanduser(p)))
            if isinstance(d, dict):
                for v in d.values():
                    if isinstance(v, dict) and v.get("oauth_token"):
                        return v["oauth_token"]
        except Exception:
            pass
    return None

def copilot():
    tok = _copilot_token()
    if not tok:
        return {"ok": False, "error": "no GitHub Copilot login"}
    req = urllib.request.Request("https://api.github.com/copilot_internal/user", headers={
        "Authorization": f"token {tok}",
        "Accept": "application/json",
        "User-Agent": "GitHubCopilotChat/0.26.7",
        "Editor-Version": "vscode/1.99.3",
        "Editor-Plugin-Version": "copilot-chat/0.26.7",
        "X-Github-Api-Version": "2025-04-01",
    })
    try:
        d = json.load(urllib.request.urlopen(req, timeout=15))
    except urllib.error.HTTPError as e:
        return {"ok": False, "error": "Copilot login expired: re-authenticate in pi" if e.code in (401, 403) else f"HTTP {e.code}"}
    except Exception as e:
        return {"ok": False, "error": str(e)}

    snaps = d.get("quota_snapshots") or {}
    resets_at = d.get("quota_reset_date_utc") or d.get("quota_reset_date")
    labels = [("chat", "Chat"), ("completions", "Completions"), ("premium_interactions", "Premium")]
    seen = set()
    ordered = []
    for k, name in labels:
        if k in snaps and isinstance(snaps[k], dict):
            ordered.append((k, name, snaps[k]))
            seen.add(k)
    for k, v in snaps.items():
        if k not in seen and isinstance(v, dict):
            ordered.append((k, k.replace("_", " ").title(), v))

    rows = []
    for _k, name, snap in ordered:
        unlimited = bool(snap.get("unlimited"))
        entitlement = snap.get("entitlement")
        has_quota = snap.get("has_quota", True)
        if not unlimited and (not has_quota or (entitlement is not None and entitlement <= 0)):
            continue
        if unlimited:
            used = 0.0
            detail = "unlimited"
        else:
            pct_rem = snap.get("percent_remaining")
            used = round(max(0.0, min(100.0, 100.0 - float(pct_rem))), 1) if pct_rem is not None else 0.0
            rem = snap.get("remaining")
            detail = f"{rem}/{entitlement} left" if rem is not None and entitlement is not None else ""
        rows.append({"label": name, "used": used, "resets_at": resets_at, **({"detail": detail} if detail else {})})

    sku = str(d.get("access_type_sku") or "")
    if "educational" in sku:
        plan = "edu"
    elif sku.startswith("free"):
        plan = "free"
    else:
        plan = d.get("copilot_plan") or "copilot"
    if not rows:
        return {"ok": False, "error": "no Copilot quota snapshots"}
    return {"ok": True, "plan": plan, "rows": rows}

if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else ""
    if which not in ("claude", "agy", "copilot"): sys.exit(__doc__)
    fn = {"claude": claude, "agy": agy, "copilot": copilot}[which]
    print(json.dumps(fn()))
