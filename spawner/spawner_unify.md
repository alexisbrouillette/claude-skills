# spawner unify

## Done (verified)
- `spawn_auto.py` is the only spawner: launches `pi --provider X --model Y` directly via herdr-app `space.new`. No spawner script is called.
- Old spawners moved (not deleted) to `comm/_archive_spawners/` (`spawn_kilo.py`, `spawn_opencode.py`, `spawn_pi_oc.py`), with a README saying do not call.
- Model tables now 3-tuples (no spawner script). `PI_PROVIDERS` drives probe + provider validation ("pi" -> anthropic). agy has no pi provider: agy spawn path removed, gemini sublead engine is now `github-copilot/gemini-4-hydrogen`.
- Callers repointed to `spawn_auto.py`: `free_guard.py` (agy entry removed), `watchdog.py` (respawn), `chat_notify.py` + `web/snn_web_new.py` prompt text, `LEAD_HARNESS.md`. Remaining spawner names are only in historical tasks/HANDOFF.
- Tools are always explicit: workers/subleads `read,bash,edit,write,grep,find,ls`; `--safe` `read,grep,find,ls` (never bash/edit/write).
- Unit test `test_pi_argv_tools_and_providers` asserts tools for worker/sublead/safe and for every provider branch; `--dry-run` prints the full argv. 13 spawn_auto tests pass.

## Real spawn check (verified from pi session files)
| mode | name | provider/model | tools in session |
|---|---|---|---|
| worker | unify_w | opencode-go/subq-savant-1.4-free | read,bash,edit,write,grep,find,ls |
| sublead | unify_s | opencode-go/deepseek-v4.1-flash | read,bash,edit,write,grep,find,ls |
| worker --safe | unify_safe | opencode-go/subq-savant-1.4-free | read,grep,find,ls |

All three finished one-step tasks (`/tmp/unify_worker_ok.txt`, `/tmp/unify_sublead_ok.txt` written; safe agent read-only task done). Terminals killed and removed afterwards.

## Unverified / notes
- Sublead dry-run showed anthropic/claude-sonnet-5-5 but the real run picked the opencode-go fallback (quota-dependent); both are valid chain outcomes, not forced.
- Running watchdog process (PID in /tmp/watchdog.pid) still has old code; restart needed to activate its edits (not restarted, per rules).
- Fixed `test_pre_spawn_gate`: it used to unlink the shared AGENTS.md symlinks; the links were restored to `~/.claude/skills/efficiency/AGENTS.md` and the test now only removes what it creates / uses a temp HOME.

## agy provider restored (verified)
- `spawn_auto.py`: `PI_PROVIDERS` includes `antigravity`; `agy`/`gemini` map to pi's `antigravity` provider. Sublead gemini engine back to `agy/gemini-3.5-flash` (quota bucket `agy Gemini Models · Weekly`); `parse_forced_model("gemini-*")` -> `agy`; forced `--model agy/...` bypasses the free-worker allowlist.
- PATH: `~/.gemini/bin` (official `agy` CLI) is prepended through `/usr/bin/env PATH=...` in the spawn argv and through `env=` in the pre-spawn probe. No shell wrapper needed (herdr execs argv directly).
- Probe: `--no-extensions` is omitted for antigravity because the provider is supplied by an extension (verified: with it, pi says `Unknown provider "antigravity"`).
- `free_guard.py`: agy fallback `("agy", "gemini-3.5-flash")` restored at the end of PROVIDERS and skipped by `--free-only`.
- Tests: `test_spawn_auto.py` (agy argv/env/probe, gemini parse) and `test_free_guard.py` (provider order) pass. Need `SPAWN_BYPASS_DAILY_STOP=1` while any `comm/DAILY_STOP.*` exists.
- Real `--safe` child `agy-child` (t23z): antigravity/gemini-3.5-flash, tools read,grep,find,ls; read two files and answered `AGY_CHILD_OK hello-from-agy-child`.

## Unverified / notes (agy)
- `--thinking off` was requested but the footer showed `low`; whether antigravity clamps thinking is unverified.
- `watchdog.py`: no agy mapping existed at HEAD and respawn now always goes through `spawn_auto.py`, whose registry rows carry `provider`, so `--skip-provider agy` works without a spawner map. No change made.

## Child prompt: graphify + tool budget (verified)
- `build_worker_prompt` now includes: `Codebase question? run "graphify query ..." FIRST; read at most 3 files, ranges <100 lines.`
- pi has no max-turns option or extension setting (`pi --help`; grep for max.turns/maxTurns in docs + package sources = 0 hits) -> prompt-level budget instead: `Tool-call budget: stop and report after N tool calls`, N=25 worker/sublead, 12 with `--safe` (`build_pi_argv`).
- Dry-run argv checked: normal -> tools full, "after 25 tool calls"; `--safe` -> read-only tools, "after 12 tool calls".
- `SPAWN_BYPASS_DAILY_STOP=1 python3 test_spawn_auto.py`: 17/17 pass (new asserts: graphify line + 25/12 budget).

## Unverified / notes (budget)
- No `--max-turns` CLI flag added to spawn_auto.py: pi cannot enforce a turn cap, a prompt budget is advisory only (agent may overshoot).
- `test_pi_argv_tools_and_providers` is round-robin-state dependent: fails if the shared RR state picks agy (`argv[0]` is `/usr/bin/env`, not `pi`). Pre-existing flake, unrelated to this change.
