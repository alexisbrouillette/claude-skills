#!/usr/bin/env python3
"""Smart spawner: picks the best free/quota-aware model and launches it directly with pi (the only spawner).
Usage:
  Worker (default):      spawn_auto.py GROUP NAME --role worker --task-file inbox.md [--folder DIR] [--parent lead]
  Sub-lead:              spawn_auto.py GROUP NAME --role sublead --task-file inbox.md [--folder DIR] [--parent lead]
  Forced model (lead):   spawn_auto.py GROUP NAME --model anthropic/claude-haiku-5-5:low --task-file inbox.md [--thinking low]
  Lead model picker:     spawn_auto.py --pick-lead
  Dry-run (no spawn):    spawn_auto.py ... --dry-run
  Explain choice:        spawn_auto.py ... --explain
Watchdog hook: comm/watchdog.py watches herdr spaces named (agy|copilot|kilo|pi)-<name> and respawns stalled agents via comm/spawn_registry.jsonl.
"""
import argparse, json, os, subprocess, sys, time, importlib.util
from pathlib import Path
from datetime import datetime, timezone

HERE = Path(__file__).parent
COMM = HERE
LOG_FILE = COMM / "spawn_auto.log"
RR_FILE = COMM / "spawn_rr.json"
REGISTRY_FILE = COMM / "spawn_registry.jsonl"
HEALTH_FILE = COMM / "spawn_health.json"
HEALTH_WINDOW = 7200  # seconds; fails older than this are ignored
HEALTH_MAX_FAILS = 2  # unhealthy if >= this many fails within HEALTH_WINDOW
QUOTA_LOG = COMM / "quota_log.jsonl"
CLAUDE_USAGE = COMM / "claude_usage.sh"
GO_KEY = Path.home() / ".config" / "opencode" / "go.key"

# NVIDIA provider: secret lives in ~/.config/nvidia/agent.env, loaded into child env only,
# never printed, echoed, or logged.
NVIDIA_ENV_FILE = Path.home() / ".config" / "nvidia" / "agent.env"


def load_nvidia_env() -> dict:
    """Load NVIDIA provider env file into a dict (values never logged/printed)."""
    env: dict = {}
    try:
        if NVIDIA_ENV_FILE.exists():
            for line in NVIDIA_ENV_FILE.read_text().splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
                    v = v[1:-1]
                if k:
                    env[k] = v
    except Exception:
        pass
    return env

# Import rates module for BURNING penalty
RATES_PATH = COMM / "quota" / "rates.py"
if RATES_PATH.exists():
    spec = importlib.util.spec_from_file_location("rates", RATES_PATH)
    rates_module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rates_module)
else:
    rates_module = None

# ─── Provider configs ───
WORKER_FREE_MODELS = [
    # (provider, model, display_name)
    ("kilo", "kilo-auto/free", "kilo-auto/free"),
    ("opencode-go", "opencode-go/subq-savant-1.5", "opencode-go/subq-savant-1.5"),
    ("opencode", "opencode/deepseek-v4.1-flash-free", "opencode/deepseek-v4.1-flash-free"),
    ("nvidia", "nvidia/nemotron-3.5-super-vl-120b-a12b", "nvidia/nemotron-3.5-super-vl-120b-a12b"),
    ("kilo", "nvidia/nemotron-3-ultra-550b-a55b:free", "nvidia/nemotron-3-ultra-550b-a55b:free"),
    # NOTE: meta/muse-ember is DEAD, never use
]

# Escalation chain when WORKER_FREE_MODELS are unavailable or fail (>= HEALTH_MAX_FAILS).
# Capped at agy hydrogen (antigravity/gemini-4-hydrogen).
WORKER_FALLBACK_MODELS = [
    ("opencode", "opencode/deepseek-v4.1-flash", "deepseek-v4.1-flash (fallback)"),
    ("opencode-go", "opencode-go/deepseek-v4.1-flash", "deepseek-v4.1-flash paid (fallback)"),
    ("antigravity", "gemini-4-hydrogen", "gemini-4-hydrogen (agy)"),
]

OPENCODE_ALLOWLIST = frozenset({
    "opencode-go/subq-savant-1.5",
    "opencode-go/deepseek-v4.1-flash",
    "opencode-go/mimo-flash",
    "opencode-go/minimax-m4",
    "opencode/deepseek-v4.1-flash",
    "opencode/deepseek-v4.1-flash-free",
    "opencode/subq-savant-1.5",
})

# ─── Paid-model rule ───
# A "paid" model is any model not in FREE_MODEL_IDS. It is allowed only if all hold:
# (a) it is the single approved fallback, (b) its provider's latest quota row is
# < 50% weekly and < 80% 5h, (c) < 3 paid spawns today (spawn_registry.jsonl by date).
# Otherwise the spawn is refused with an error + log line. Never retry a paid model.
APPROVED_PAID_FALLBACK = "opencode-go/deepseek-v4.1-flash"
# opencode/deepseek-v4.1-flash is the free-tier name of the same model (see the fallback note above).
FREE_MODEL_IDS = frozenset([m if "/" in m else f"{p}/{m}" for p, m, _ in WORKER_FREE_MODELS] + ["opencode/deepseek-v4.1-flash"])
PAID_WEEKLY_MAX = 50.0
PAID_FIVE_HOUR_MAX = 80.0
PAID_MAX_PER_DAY = 3
# provider -> (weekly quota label, 5-hour quota label) in quota_log.jsonl rows
QUOTA_BUCKETS = {
    "anthropic": ("claude Weekly", "claude 5-hour"),
    "pi": ("claude Weekly", "claude 5-hour"),
    "copilot": ("copilot Premium", "copilot Premium"),
    "github-copilot": ("copilot Premium", "copilot Premium"),
    "agy": ("agy Gemini Models · Weekly", "agy Gemini Models · Five Hour"),
    "gemini": ("agy Gemini Models · Weekly", "agy Gemini Models · Five Hour"),
}

THINKING_LEVELS = frozenset({"off", "minimal", "low", "medium", "high", "xhigh", "max"})
# Explicit --tools on every spawn: workers get the full builtin set, --safe gets read-only.
FULL_TOOLS = "read,bash,edit,write,grep,find,ls"
SAFE_TOOLS = "read,grep,find,ls"
# Slim workers skip the context they don't need (skills, AGENTS.md/CLAUDE.md, prompt templates, MCP, extensions).
# Extensions stay on for antigravity: the provider itself lives in an extension.
SLIM_FLAGS = ("--no-skills", "--no-context-files", "--no-prompt-templates", "--no-mcp", "--no-extensions")
PROVIDER_ALIASES = {"claude": "anthropic", "claude-code": "anthropic", "pi": "anthropic", "copilot": "github-copilot"}
# Providers pi can actually run (agy runs through pi's antigravity provider extension).
PI_PROVIDERS = frozenset({"anthropic", "github-copilot", "kilo", "nvidia", "opencode", "opencode-go", "antigravity"})
# Official agy CLI is not on the default PATH; the antigravity extension needs it there.
AGY_BIN = os.path.expanduser("~/.gemini/bin")
AGY_MODELS = frozenset({"claude-opus-4-6", "claude-sonnet-4-6", "gemini-3.1-pro", "gemini-3.5-flash",
                       "gemini-3.6-flash", "gemini-3.7-flash", "gemini-3.8-flash", "gpt-oss-120b"})
MODEL_ALIASES = {"haiku": "claude-haiku-5-5", "claude-haiku": "claude-haiku-5-5", "sonnet": "claude-sonnet-5-5", "claude-sonnet": "claude-sonnet-5-5"}

SUBLEAD_ENGINES = [
    # (engine_id, provider, model, display_name)
    ("deepseek", "opencode-go", "opencode-go/deepseek-v4.1-flash", "deepseek (opencode-go)"),
    ("claude_sonnet_low", "anthropic", "anthropic/claude-sonnet-5-5", "claude-sonnet-5-5 low (pi)"),
    ("gemini_hydrogen_low", "agy", "gemini-3.5-flash", "gemini-3.5-flash (agy)"),
]

# Quota score threshold for sublead (skip if below)
SUBLEAD_QUOTA_THRESHOLD = 1e-6

# ─── Helpers ───
def log_choice(msg: str):
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    with LOG_FILE.open("a") as f:
        f.write(f"{datetime.now().isoformat()} {msg}\n")

def read_rr():
    if RR_FILE.exists():
        try:
            return json.loads(RR_FILE.read_text())
        except Exception:
            pass
    return {"index": 0}

def write_rr(data):
    RR_FILE.write_text(json.dumps(data))

def read_health(health_file: Path | None = None) -> dict:
    """Read spawn health memory {model: {"fails": [unix_ts, ...]}}."""
    path = health_file or HEALTH_FILE
    if path.exists():
        try:
            return json.loads(path.read_text())
        except Exception:
            pass
    return {}

def write_health(data: dict, health_file: Path | None = None):
    path = health_file or HEALTH_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))

def report_fail(model: str, health_file: Path | None = None, now: float | None = None):
    """Append a fail timestamp for model to the health memory."""
    data = read_health(health_file)
    entry = data.setdefault(model, {"fails": []})
    entry.setdefault("fails", []).append(int(now if now is not None else time.time()))
    write_health(data, health_file)

def is_unhealthy(model: str, health_file: Path | None = None, now: float | None = None) -> bool:
    """True if model has >= HEALTH_MAX_FAILS fails within the last HEALTH_WINDOW seconds."""
    data = read_health(health_file)
    fails = data.get(model, {}).get("fails", [])
    now = now if now is not None else time.time()
    recent = [ts for ts in fails if now - ts <= HEALTH_WINDOW]
    return len(recent) >= HEALTH_MAX_FAILS

def latest_quota_rows() -> dict | None:
    """Rows of the latest quota_log.jsonl entry, or None."""
    try:
        lines = QUOTA_LOG.read_text().strip().splitlines()
        return json.loads(lines[-1]).get("rows", {}) if lines else None
    except Exception:
        return None

def _quota_used(rows: dict, provider: str) -> tuple[float, float] | None:
    """(weekly %, 5h %) used for provider, or None if unknown."""
    if provider in ("opencode", "opencode-go"):
        go = rows.get("opencode_go") or {}
        weekly = (go.get("weekly") or {}).get("used")
        five_hour = (go.get("rolling") or {}).get("used")
        return (weekly, five_hour) if weekly is not None and five_hour is not None else None
    labels = QUOTA_BUCKETS.get(provider)
    if not labels:
        return None
    used = []
    for label in labels:
        u = (rows.get(label) or {}).get("used")
        if u is None:
            return None
        used.append(u)
    return used[0], used[1]

def paid_spawns_today(registry_file: Path | None = None, today: str | None = None) -> int:
    """Count paid-model spawns registered today (legacy lines without ts cannot be dated)."""
    path = registry_file or REGISTRY_FILE
    today = today or datetime.now().strftime("%Y-%m-%d")
    count = 0
    if not path.exists():
        return 0
    for line in path.read_text().splitlines():
        try:
            entry = json.loads(line)
        except Exception:
            continue
        if str(entry.get("ts", "")).startswith(today) and entry.get("model") not in FREE_MODEL_IDS:
            count += 1
    return count

def paid_model_allowed(provider: str, model: str, quota_rows: dict | None = None,
                       registry_file: Path | None = None, today: str | None = None) -> bool:
    """Apply the paid-model rule; refuse with error+log when it does not pass."""
    full = model if "/" in model else f"{provider}/{model}"
    if full in FREE_MODEL_IDS:
        return True
    reason = None
    if full != APPROVED_PAID_FALLBACK:
        reason = f"not the approved paid fallback ({APPROVED_PAID_FALLBACK})"
    else:
        rows = quota_rows if quota_rows is not None else latest_quota_rows()
        used = _quota_used(rows or {}, provider)
        if used is None:
            reason = "no quota data for provider"
        elif used[0] >= PAID_WEEKLY_MAX or used[1] >= PAID_FIVE_HOUR_MAX:
            reason = (f"quota weekly {used[0]:.0f}% (max {PAID_WEEKLY_MAX:.0f}%) "
                      f"or 5h {used[1]:.0f}% (max {PAID_FIVE_HOUR_MAX:.0f}%)")
        else:
            count = paid_spawns_today(registry_file, today)
            if count >= PAID_MAX_PER_DAY:
                reason = f"{count} paid spawns today (max {PAID_MAX_PER_DAY})"
    if reason is None:
        return True
    msg = f"refused paid model {full}: {reason}"
    print(f"Error: {msg}", file=sys.stderr)
    log_choice(f"ERROR {msg}")
    return False

def worker_model_allowed(provider: str, model: str) -> bool:
    """True only for WORKER_FREE_MODELS or the allowed deepseek fallback."""
    full = model if "/" in model else f"{provider}/{model}"
    allowed = [m if "/" in m else f"{p}/{m}" for p, m, _ in WORKER_FREE_MODELS + WORKER_FALLBACK_MODELS]
    return full in allowed

def check_opencode_allowlist(provider: str, model: str) -> bool:
    """Allow only approved cheap/free opencode/opencode-go models; refuse others with error+log."""
    full = model if "/" in model else f"{provider}/{model}"
    if provider not in ("opencode", "opencode-go") and not full.startswith(("opencode/", "opencode-go/")):
        return True
    if full in OPENCODE_ALLOWLIST:
        return True
    msg = f"refused opencode model {full}: not in allowlist"
    print(f"Error: {msg}", file=sys.stderr)
    log_choice(f"ERROR {msg}")
    return False

def probe_model(provider: str, model: str, timeout=60) -> bool:
    """Send a one-line prompt to the model via pi, expect 'OK' back. Returns True if alive."""
    prov = PROVIDER_ALIASES.get(provider, provider)
    prov = "antigravity" if prov in ("agy", "gemini") else prov
    if prov not in PI_PROVIDERS:
        return False
    try:
        # antigravity is supplied by an extension, so --no-extensions would hide it
        cmd = ["pi"] + ([] if prov == "antigravity" else ["--no-extensions"]) + ["--provider", prov, "--model", model, "-p", "Reply with exactly: OK"]
        env = {**os.environ, "PATH": AGY_BIN + os.pathsep + os.environ.get("PATH", "")}
        if prov == "nvidia":
            env.update(load_nvidia_env())
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
        out = (r.stdout + r.stderr).strip()
        return "OK" in out and r.returncode == 0
    except subprocess.TimeoutExpired:
        return False
    except Exception:
        return False

# ─── Pre-spawn Gate ───
def pre_spawn_gate(args):
    import sys, os, re, logging
    from pathlib import Path
    # (a) PAUSED
    paused_file = COMM / "PAUSED"
    if paused_file.exists() and not (str(args.name).startswith("test") or os.environ.get("SPAWN_ALLOW_PAUSED") == "1"):
        msg = f"Pre-spawn blocked: {paused_file} exists"
        print(msg, file=sys.stderr)
        log_choice(f"ERROR pre_spawn_gate {msg}")
        sys.exit(1)
    # (b) task_file missing/empty
    task_file = Path(args.task_file)
    if not task_file.exists() or task_file.stat().st_size == 0:
        msg = f"Pre-spawn blocked: task_file {task_file} missing or empty"
        print(msg, file=sys.stderr)
        log_choice(f"ERROR pre_spawn_gate {msg}")
        sys.exit(1)
    # (c) AGENTS.md symlink check (pi is the only harness)
    link = Path.home()/".pi"/"agent"/"AGENTS.md"
    if not link.is_symlink() or not link.exists():
        msg = f"Pre-spawn blocked: symlink missing/broken: {link}"
        print(msg, file=sys.stderr)
        log_choice(f"ERROR pre_spawn_gate {msg}")
        sys.exit(1)
    for stop in ([] if os.environ.get("SPAWN_BYPASS_DAILY_STOP") == "1" else sorted(COMM.glob("DAILY_STOP.*"))):
        msg = f"Pre-spawn blocked: daily stop active: {stop}"
        print(msg, file=sys.stderr)
        log_choice(f"ERROR pre_spawn_gate {msg}")
        sys.exit(1)
    # (d) Multi-STEP heading check
    with task_file.open() as f:
        steps = sum(1 for line in f if re.match(r'^#+\s*STEP\b', line))
    if steps > 1:
        msg = f"Pre-spawn blocked: task_file {task_file} has {steps} STEP headings (>1)"
        print(msg, file=sys.stderr)
        log_choice(f"ERROR pre_spawn_gate {msg}")
        sys.exit(1)

# ─── Quota score calculation ───
def parse_iso(ts: str) -> datetime:
    """Parse ISO timestamp, handle Z and +/- offsets."""
    ts = ts.replace("Z", "+00:00")
    return datetime.fromisoformat(ts)

def hours_until(reset_str: str | None) -> float | None:
    if not reset_str:
        return None
    try:
        reset_dt = parse_iso(reset_str)
        now = datetime.now(timezone.utc)
        diff = (reset_dt - now).total_seconds() / 3600
        return max(diff, 0.01)  # avoid div by zero
    except Exception:
        return None

def get_quota_from_log() -> dict | None:
    """Read tail -1 of quota_log.jsonl if < 20 min old and collector alive."""
    if not QUOTA_LOG.exists():
        return None
    try:
        # Check collector PID
        pid_file = COMM / "quota" / "collect.pid"
        collector_alive = False
        if pid_file.exists():
            pid = int(pid_file.read_text().strip())
            try:
                os.kill(pid, 0)
                collector_alive = True
            except OSError:
                pass
        if not collector_alive:
            return None

        lines = QUOTA_LOG.read_text().strip().splitlines()
        if not lines:
            return None
        last = json.loads(lines[-1])
        t_str = last.get("t", "")
        log_time = parse_iso(t_str)
        now = datetime.now(timezone.utc)
        age_min = (now - log_time).total_seconds() / 60
        if age_min > 20:
            return None
        return last.get("rows", {})
    except Exception:
        return None

def get_opencode_go_usage() -> dict | None:
    """Fallback: curl opencode.ai usage with Bearer token."""
    if not GO_KEY.exists():
        return None
    try:
        import urllib.request
        key = GO_KEY.read_text().strip()
        req = urllib.request.Request(
            "https://opencode.ai/inference/go/v1/usage",
            headers={
                "Authorization": f"Bearer {key}",
                "User-Agent": "snn-quota-collector/1.0",
                "Accept": "application/json",
            },
        )
        with urllib.request.urlopen(req, timeout=30) as r:
            u = json.loads(r.read().decode())["usage"]
        return {w: {"used": float(u[w]["percent"]) if u[w].get("percent") is not None else None,
                    "api_reset": u[w].get("resetsAt")} for w in ("rolling", "weekly", "monthly") if w in u}
    except Exception:
        return None

def get_claude_usage() -> dict | None:
    """Fallback: run claude_usage.sh. Returns dict with rows as {label: {used, api_reset}}."""
    try:
        r = subprocess.run(["bash", str(CLAUDE_USAGE)], capture_output=True, text=True, timeout=40)
        data = json.loads(r.stdout)
        rows = {}
        for item in data.get("rows", []):
            rows[f"claude {item['label']}"] = {"used": item["used"], "api_reset": item["resets_at"]}
        return {"rows": rows}
    except Exception:
        return None

def compute_scores(rows: dict) -> dict:
    """Compute quota score = (1 - used/100) / hours_until_reset for each provider bucket.
    Higher score = more quota left relative to time until reset = better to spend here.
    For opencode_go: score = min(weekly_score, monthly_score).
    Apply BURNING penalty (x0.5) if rates.py says bucket is burning."""
    scores = {}
    
    # Get burning penalties from rates module
    burning_penalties = {}
    if rates_module:
        try:
            rate_results = rates_module.compute_all_rates()
            for bucket, r in rate_results.items():
                if r.get("burning"):
                    burning_penalties[bucket] = 0.5
        except Exception:
            pass

    for bucket, data in rows.items():
        used = data.get("used")
        reset = data.get("api_reset")
        if used is None or reset is None:
            continue
        frac_left = max(0.0, 1.0 - used / 100.0)
        hrs = hours_until(reset)
        if hrs is None or hrs <= 0:
            continue
        score = frac_left / hrs
        # Apply BURNING penalty
        penalty = burning_penalties.get(bucket, 1.0)
        scores[bucket] = score * penalty

    # Special handling for opencode_go: min of weekly and monthly
    if "opencode_go" in rows:
        go = rows["opencode_go"]
        weekly = go.get("weekly", {})
        monthly = go.get("monthly", {})
        w_used = weekly.get("used"); w_reset = weekly.get("api_reset")
        m_used = monthly.get("used"); m_reset = monthly.get("api_reset")
        w_score = m_score = None
        if w_used is not None and w_reset is not None:
            w_frac = max(0.0, 1.0 - w_used / 100.0)
            w_hrs = hours_until(w_reset)
            if w_hrs and w_hrs > 0:
                w_score = w_frac / w_hrs
        if m_used is not None and m_reset is not None:
            m_frac = max(0.0, 1.0 - m_used / 100.0)
            m_hrs = hours_until(m_reset)
            if m_hrs and m_hrs > 0:
                m_score = m_frac / m_hrs
        if w_score is not None and m_score is not None:
            base = min(w_score, m_score)
        elif w_score is not None:
            base = w_score
        elif m_score is not None:
            base = m_score
        else:
            base = None
        if base is not None:
            # Apply penalty for opencode_go.weekly (the limiting factor)
            penalty = burning_penalties.get("opencode_go.weekly", 1.0)
            scores["opencode_go"] = base * penalty

    return scores

def get_quota_scores() -> dict:
    """Main entry: get quota scores from log or fallbacks."""
    rows = get_quota_from_log()
    if rows is None:
        # Fallbacks
        rows = {}
        go = get_opencode_go_usage()
        if go:
            rows["opencode_go"] = go
        claude = get_claude_usage()
        if claude:
            for k, v in claude.get("rows", {}).items():
                rows[k] = v
    return compute_scores(rows)

def print_score_table(scores: dict):
    print("Quota Scores (higher = spend here):")
    print(f"{'Bucket':<40} {'Score':>10}")
    print("-" * 52)
    for bucket, score in sorted(scores.items(), key=lambda x: -x[1]):
        print(f"{bucket:<40} {score:>10.6f}")

# ─── Role implementations ───
def run_worker(args, dry_run=False, explain=False) -> int:
    """Try free models in order, probe each, spawn first that works; then the allowed fallback."""
    if not dry_run:
        pre_spawn_gate(args)
    skip_providers = set(getattr(args, "skip_provider", None) or [])
    for tier, models in (("free", WORKER_FREE_MODELS), ("fallback", WORKER_FALLBACK_MODELS)):
        if tier == "fallback":
            print("[worker] Free models exhausted, trying allowed deepseek fallback", file=sys.stderr)
            log_choice("worker free chain exhausted -> deepseek-v4.1-flash fallback")
        for provider, model, display in models:
            if provider in skip_providers:
                if explain:
                    print(f"[worker] Skip {display}: provider {provider} skipped")
                log_choice(f"worker skip {provider}:{model} (skip-provider)")
                continue
            if not check_opencode_allowlist(provider, model):
                continue
            full = model if "/" in model else f"{provider}/{model}"
            is_paid = full not in FREE_MODEL_IDS
            if not paid_model_allowed(provider, model):
                if explain:
                    print(f"[worker] Skip {display}: paid-model rule refused")
                continue
            if is_unhealthy(model):
                if explain:
                    print(f"[worker] Skip {display}: unhealthy (>= {HEALTH_MAX_FAILS} recent fails)")
                log_choice(f"worker skip {provider}:{model} (unhealthy)")
                continue
            if explain:
                print(f"[worker] Trying {display} ({provider})...")
            log_choice(f"worker probe {provider}:{model}")
            if probe_model(provider, model):
                if explain:
                    print(f"[worker] Probe OK -> {display}")
                log_choice(f"worker choose {provider}:{model}")
                if dry_run:
                    print("DRY-RUN argv: " + json.dumps(build_pi_argv(args, provider, model)))
                    return 0
                return spawn_agent(args, provider, model)
            else:
                if explain:
                    print(f"[worker] Probe failed/timeout -> {display}")
                log_choice(f"worker skip {provider}:{model} (probe failed)")
                if is_paid:
                    print("[worker] Paid model failed; not retrying on a paid model", file=sys.stderr)
                    log_choice(f"worker paid model {full} failed -> no retry")
                    continue
    print("[worker] All free providers and fallback exhausted", file=sys.stderr)
    log_choice("worker exhausted all providers")
    return 1

def run_sublead(args, dry_run=False, explain=False) -> int:
    """Round-robin among 3 engines, skipping those below quota threshold."""
    if not dry_run:
        pre_spawn_gate(args)
    rr = read_rr()
    scores = get_quota_scores()
    engines = SUBLEAD_ENGINES.copy()
    skip_providers = set(getattr(args, "skip_provider", None) or [])
    start_idx = rr.get("index", 0) % len(engines)
    tried = 0
    while tried < len(engines):
        idx = (start_idx + tried) % len(engines)
        engine_id, provider, model, display = engines[idx]
        tried += 1
        if provider in skip_providers:
            if explain:
                print(f"[sublead] Skip {display}: provider {provider} skipped")
            log_choice(f"sublead skip {engine_id} (skip-provider)")
            continue
        if not check_opencode_allowlist(provider, model):
            continue
        # Check quota score for this engine
        # Map engine to score bucket
        score = None
        if engine_id == "deepseek":
            score = scores.get("opencode_go") or scores.get("free OpenCode free (Zen)")
        elif engine_id == "claude_sonnet_low":
            score = scores.get("claude Weekly") or scores.get("agy Claude and GPT models · Weekly")
        elif engine_id == "gemini_hydrogen_low":
            score = scores.get("agy Gemini Models · Weekly")
        if score is not None and score < SUBLEAD_QUOTA_THRESHOLD:
            if explain:
                print(f"[sublead] Skip {display}: quota score {score:.6f} < {SUBLEAD_QUOTA_THRESHOLD}")
            log_choice(f"sublead skip {engine_id} (score {score:.6f} < threshold)")
            continue
        if explain:
            print(f"[sublead] Trying {display} (score={score})...")
        log_choice(f"sublead probe {engine_id}:{provider}:{model}")
        if probe_model(provider, model):
            if explain:
                print(f"[sublead] Probe OK -> {display}")
            log_choice(f"sublead choose {engine_id}:{provider}:{model}")
            # Update round-robin index to NEXT engine
            rr["index"] = (idx + 1) % len(engines)
            write_rr(rr)
            if dry_run:
                print("DRY-RUN argv: " + json.dumps(build_pi_argv(args, provider, model)))
                return 0
            return spawn_agent(args, provider, model)
        else:
            if explain:
                print(f"[sublead] Probe failed -> {display}")
            log_choice(f"sublead skip {engine_id} (probe failed)")
    print("[sublead] All engines exhausted or below threshold", file=sys.stderr)
    log_choice("sublead exhausted all engines")
    return 1

def run_pick_lead(dry_run=False, explain=False) -> int:
    """Print the engine with the best quota score."""
    scores = get_quota_scores()
    if explain:
        print_score_table(scores)
    # Map engines to their primary score bucket
    engine_scores = {}
    for engine_id, provider, model, display in SUBLEAD_ENGINES:
        score = None
        if engine_id == "deepseek":
            score = scores.get("opencode_go") or scores.get("free OpenCode free (Zen)")
        elif engine_id == "claude_sonnet_low":
            score = scores.get("claude Weekly") or scores.get("agy Claude and GPT models · Weekly")
        elif engine_id == "gemini_hydrogen_low":
            score = scores.get("agy Gemini Models · Weekly")
        if score is not None:
            engine_scores[engine_id] = (score, display, provider, model)
    if not engine_scores:
        print("No quota data available for lead pick", file=sys.stderr)
        return 1
    best_id, (best_score, best_display, best_provider, best_model) = max(engine_scores.items(), key=lambda x: x[1][0])
    print(f"Recommended lead model: {best_display} (score={best_score:.6f})")
    log_choice(f"pick-lead recommend {best_id}:{best_provider}:{best_model} score={best_score:.6f}")
    if dry_run:
        print(f"DRY-RUN: would use {best_display} ({best_provider}/{best_model})")
    return 0

def build_pi_argv(args, provider: str, model: str, thinking: str | None = None) -> list[str]:
    """The one spawner argv: pi with an explicit provider, model and tool allowlist."""
    provider = PROVIDER_ALIASES.get(provider, provider)
    provider = "antigravity" if provider in ("agy", "gemini") else provider
    slim = getattr(args, "slim", False)
    argv = [os.path.expanduser("~/.pi/agent/bin/pi"), "--provider", provider, "--model", model, "--name", args.name,
            "--thinking", thinking or "off", "--tools", SAFE_TOOLS if args.safe else FULL_TOOLS]
    if slim:
        argv.extend(f for f in SLIM_FLAGS if not (f == "--no-extensions" and provider == "antigravity"))
    argv.append(build_worker_prompt(args.group, args.name, args.role, args.parent, args.task_file,
                                    max_turns=12 if args.safe else 25, slim=slim))
    if provider == "antigravity":
        # herdr execs argv directly, so put agy on PATH through env instead of a shell wrapper
        argv = ["/usr/bin/env", "PATH=" + AGY_BIN + os.pathsep + os.environ.get("PATH", "")] + argv
    return argv

def parse_forced_model(spec: str, thinking: str | None = None) -> tuple[str, str, str | None]:
    """Parse --model spec (e.g. 'anthropic/claude-haiku-5-5:low', 'claude code haiku low') into (provider, model_id, thinking)."""
    s = spec.strip()
    if " " in s:
        parts = s.lower().split()
        if parts[-1] in THINKING_LEVELS and thinking is None:
            thinking = parts.pop()
        if len(parts) >= 2 and parts[0] == "claude" and parts[1] == "code":
            parts = ["anthropic"] + parts[2:]
        s = parts[0] + "/" + "-".join(parts[1:]) if len(parts) > 1 else parts[0]
    if ":" in s:
        head, tail = s.rsplit(":", 1)
        if tail in THINKING_LEVELS:
            s = head
            thinking = thinking or tail
    if "/" in s:
        prov, model_id = s.split("/", 1)
        prov = PROVIDER_ALIASES.get(prov, prov)
    else:
        model_id = s
        if model_id in MODEL_ALIASES or model_id.startswith("claude-"):
            prov = "anthropic"
        elif model_id.startswith("gemini-"):
            prov = "agy"
        elif model_id.startswith("gpt-"):
            prov = "github-copilot"
        else:
            prov = "opencode-go"
    model_id = MODEL_ALIASES.get(model_id, model_id)
    return prov, model_id, thinking

def build_worker_prompt(group: str, name: str, role: str, parent: str, task_file: str, max_turns: int = 25, slim: bool = False) -> str:
    chat = os.path.expanduser("~/.claude/skills/agent-chat/scripts/chat.py")
    task = os.path.abspath(task_file)
    if slim:
        return (
            f"You are '{name}' ({role}) in group '{group}', child of '{parent}'. Task: {task} - read it now, do it, then stop. "
            f"Chat ONLY via: python3 {chat} post {group} --from {name} --to {parent} --text '...' --kind result; "
            f"status: python3 {chat} status {group} {name} --state done --task '...'. Caveman, 1-3 lines, no self-talk (end turn with 'ok.'). "
            f"Codebase question? `graphify query \"<q>\" --graph ~/Documents/projets/snn/agy_lab/comm/graphify-out/graph.json` FIRST. "
            f"Stop after {max_turns} tool calls. Never rm -rf/git reset --hard/git clean/pkill -f; no edits outside your folder; never touch ~/.config/herdr-app or ~/.claude/skills. "
            f"Be honest about failures, never invent numbers. Do not do more than the task asks."
        )
    return (
        f"You are the '{name}' agent ({role}) in group '{group}', a child of '{parent}' (the lead). Your task is in {task}: read it now. "
        f"Talk ONLY through: python3 {chat} post {group} --from {name} --to {parent}|all|<agent> --text '...' [--kind result|alert]; "
        f"state: python3 {chat} status {group} {name} --state working|waiting|done|error --task '...'; "
            f"read: python3 {chat} read {group} --for {name} --unread (--wait 60 to block). Agent-to-agent chat: caveman, only when necessary; contact {parent} ONLY on block or once satisfied/done (kind=result). "
        f"One-step rule: do ONLY the single step in your task file, write a STATE line, post kind=result, and stop (1 task per session). "
        f"Caveman + no self-talk: zero narration/recaps in terminal (end turn with 'ok.' only); chat.py 1-3 caveman lines (numbers/paths only). "
        f"Codebase question? run `graphify query \"<q>\" --graph ~/Documents/projets/snn/agy_lab/comm/graphify-out/graph.json` FIRST; read at most 3 files, ranges <100 lines. "
        f"Tool-call budget: stop and report after {max_turns} tool calls. "
        f"Follow ~/.pi/agent/AGENTS.md (save quota, never poll, pipe stdout <30 lines, read narrowly <100 lines/5 KB, protected paths: never touch ~/.config/herdr-app or ~/.claude/skills; no rm -rf, git reset --hard, git clean). "
        f"Be honest about failures, never invent numbers. No ssh/srun/salloc, no edits outside your folder, never pkill -f. Ask the lead if unsure. Do not do more than the task asks."
    )

def run_forced(args, dry_run=False, explain=False) -> int:
    """Force a specific model requested explicitly by the lead (bypasses free chain and allowlist)."""
    if not dry_run:
        pre_spawn_gate(args)
    provider, model_id, thinking = parse_forced_model(args.model, args.thinking)
    full_model = f"{provider}/{model_id}" + (f":{thinking}" if thinking else "")
    # agy models are quota-managed through agy's own buckets, not the free-worker list
    # nvidia is a lead-forced pi provider; it is not part of the free-worker chain.
    if provider not in ("agy", "nvidia") and not getattr(args, "allow_paid", False) and not worker_model_allowed(provider, model_id):
        msg = (f"refused forced model {full_model}: worker spawns use free models only "
               f"(allowed upgrade: opencode/deepseek-v4.1-flash or opencode-go/deepseek-v4.1-flash)")
        print(f"Error: {msg}", file=sys.stderr)
        log_choice(f"ERROR {msg}")
        return 1
    log_choice(f"forced by lead: {full_model} (role={args.role}, name={args.name})")
    if explain:
        print(f"[forced] Forced by lead -> provider={provider} model={model_id} thinking={thinking or 'default'}")
    if ("antigravity" if provider in ("agy", "gemini") else provider) not in PI_PROVIDERS:
        msg = f"refused forced model {full_model}: provider {provider} is not a pi provider"
        print(f"Error: {msg}", file=sys.stderr)
        log_choice(f"ERROR {msg}")
        return 1
    if dry_run:
        print("DRY-RUN argv: " + json.dumps(build_pi_argv(args, provider, model_id, thinking)))
        return 0
    return spawn_agent(args, provider, model_id, thinking=thinking, bypass_allowlist=True)

def _record_registry(args, provider: str, model: str):
    reg_argv = [args.group, args.name, "--role", args.role, "--task-file", args.task_file, "--parent", args.parent]
    if args.folder:
        reg_argv.extend(["--folder", args.folder])
    if args.safe:
        reg_argv.append("--safe")
    if not getattr(args, "slim", False):
        reg_argv.append("--no-slim")
    for sp in (getattr(args, "skip_provider", None) or []):
        reg_argv.extend(["--skip-provider", sp])
    with REGISTRY_FILE.open("a") as f:
        f.write(json.dumps({"spawner": "spawn_auto.py", "argv": reg_argv, "cwd": os.getcwd(), "provider": provider, "model": model, "ts": datetime.now().isoformat(timespec="seconds")}) + "\n")

def spawn_agent(args, provider: str, model: str, thinking: str | None = None, bypass_allowlist: bool = False) -> int:
    """Launch pi directly (the only spawner): register the agent, then open its herdr space."""
    if not bypass_allowlist and not check_opencode_allowlist(provider, model):
        return 1
    chat = os.path.expanduser("~/.claude/skills/agent-chat/scripts/chat.py")
    folder = args.folder or os.getcwd()
    reg_model = model if "/" in model else f"{provider}/{model}"
    if thinking:
        reg_model += f":{thinking}"
    try:
        subprocess.run(
            [sys.executable, chat, "register", args.group, args.name, "--role", args.role, "--parent", args.parent, "--model", reg_model, "--task", "starting"],
            check=True,
        )
        argv = build_pi_argv(args, provider, model, thinking)
        env = {**os.environ}
        if provider == "nvidia":
            # herdr-app daemon spawns argv directly without inheriting client env;
            # inject NVIDIA_API_KEY via /usr/bin/env in argv (never echoed/logged).
            nv_env = load_nvidia_env()
            env.update(nv_env)
            if nv_env:
                argv = ["/usr/bin/env", *(f"{k}={v}" for k, v in nv_env.items())] + argv
        r = subprocess.run(
            ["herdr-app", "do", "space.new", "--name", "pi-" + args.name, "--folder", folder, "--argv", json.dumps(argv)],
            capture_output=True, text=True, check=True, env=env,
        )
        print(r.stdout.strip() or r.stderr.strip())
        _record_registry(args, provider, reg_model)
        return 0
    except subprocess.CalledProcessError as e:
        print(f"Spawn failed with exit code {e.returncode}", file=sys.stderr)
        return e.returncode

# ─── Main ───
def main():
    p = argparse.ArgumentParser(description="Smart spawner for SNN agents")
    p.add_argument("group", nargs="?", help="Group name (e.g. snn)")
    p.add_argument("name", nargs="?", help="Agent name")
    p.add_argument("--role", choices=["worker", "sublead"], default="worker", help="Role: worker (default) or sublead")
    p.add_argument("--task-file", help="Path to task file")
    p.add_argument("--parent", default="lead", help="Parent agent")
    p.add_argument("--folder", default=None, help="Working folder")
    p.add_argument("--safe", action="store_true", help="Read-only tools")
    p.add_argument("--slim", dest="slim", action="store_true", default=None, help="Slim context: no skills/context files/templates/MCP/extensions (default for workers)")
    p.add_argument("--no-slim", dest="slim", action="store_false", help="Full context (skills, AGENTS.md, extensions...)")
    p.add_argument("--dry-run", action="store_true", help="Print chosen model + reason without spawning")
    p.add_argument("--explain", action="store_true", help="Print verbose decision logic")
    p.add_argument("--pick-lead", action="store_true", help="Print recommended lead model only")
    p.add_argument("--model", default=None, help="Force a specific engine/model[:thinking] (lead override; bypasses free chain + allowlist)")
    p.add_argument("--allow-paid", action="store_true", help="Alexis-approved: let forced --model bypass free-only worker check (e.g. haiku)")
    p.add_argument("--thinking", choices=sorted(THINKING_LEVELS), default=None, help="Thinking level for forced --model (e.g. low)")
    p.add_argument("--report-fail", metavar="MODEL", default=None, help="Append a fail timestamp for MODEL to spawn_health.json")
    p.add_argument("--skip-provider", action="append", default=[], help="Skip provider(s) during model selection (used by watchdog rotation)")
    args = p.parse_args()

    if args.report_fail:
        report_fail(args.report_fail)
        print(f"Reported fail for {args.report_fail}")
        return 0

    if args.slim is None:
        args.slim = args.role == "worker"

    if args.pick_lead:
        return run_pick_lead(args.dry_run, args.explain)

    if not args.group or not args.name or not args.task_file:
        p.error("group, name, and --task-file are required (unless --pick-lead)")

    if args.model:
        return run_forced(args, args.dry_run, args.explain)

    if args.role == "worker":
        return run_worker(args, args.dry_run, args.explain)
    elif args.role == "sublead":
        return run_sublead(args, args.dry_run, args.explain)
    return 1

if __name__ == "__main__":
    sys.exit(main())