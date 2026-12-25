#!/usr/bin/env python3
"""Tests for spawn_auto.py with fake probe/quota inputs."""

import json
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch, MagicMock

# Add comm to path
sys.path.insert(0, str(Path(__file__).parent))

import spawn_auto as sa
import io, re
from types import SimpleNamespace


def test_round_robin_rotates():
    """Test that sublead round-robin rotates through engines."""
    rr_file = sa.COMM / "spawn_rr.json"
    # Backup original
    backup = None
    if rr_file.exists():
        backup = rr_file.read_text()
    
    try:
        # Reset round-robin
        sa.write_rr({"index": 0})
        rr = sa.read_rr()
        assert rr["index"] == 0
        
        # Simulate first call choosing index 0
        engines = sa.SUBLEAD_ENGINES
        idx = 0
        sa.write_rr({"index": (idx + 1) % len(engines)})
        rr = sa.read_rr()
        assert rr["index"] == 1
        
        # Simulate second call choosing index 1
        idx = 1
        sa.write_rr({"index": (idx + 1) % len(engines)})
        rr = sa.read_rr()
        assert rr["index"] == 2
        
        # Simulate third call choosing index 2, wraps to 0
        idx = 2
        sa.write_rr({"index": (idx + 1) % len(engines)})
        rr = sa.read_rr()
        assert rr["index"] == 0
        
        print("✓ test_round_robin_rotates passed")
    finally:
        if backup:
            rr_file.write_text(backup)
        else:
            rr_file.unlink(missing_ok=True)


def test_worker_fallback_order():
    """Test that worker tries providers in correct order."""
    # Mock probe_model to fail for first two, succeed for third
    call_count = [0]
    def mock_probe(provider, model, timeout=60):
        call_count[0] += 1
        if call_count[0] <= 2:
            return False
        return True
    
    with patch.object(sa, 'probe_model', side_effect=mock_probe):
        with patch.object(sa, 'spawn_agent', return_value=0) as mock_spawn:
            args = MagicMock()
            args.group = "snn"
            args.name = "test"
            args.role = "worker"
            args.task_file = "/tmp/task.md"
            args.parent = "lead"
            args.folder = None
            args.safe = False
            
            result = sa.run_worker(args, dry_run=False)
            assert result == 0
            # Should have tried 3 models (first 2 fail, 3rd succeeds)
            assert call_count[0] == 3
            # Should spawn the 3rd model (kilo-auto/free)
            mock_spawn.assert_called_once()
            call_args = mock_spawn.call_args[0]
            assert call_args[1] == "kilo"  # provider
            assert call_args[2] == "kilo-auto/free"  # model
    
    print("✓ test_worker_fallback_order passed")


def test_opencode_go_allowlist():
    """Test allowlist in spawn_auto.py and spawn_pi_oc.py (error + log, no flash-fast in defaults)."""
    import io, subprocess, sys
    from contextlib import redirect_stderr

    # Defaults must not contain flash-fast
    for _, m, _ in sa.WORKER_FREE_MODELS:
        assert "flash-fast" not in m
    for _, _, m, _ in sa.SUBLEAD_ENGINES:
        assert "flash-fast" not in m
    assert all("flash-fast" not in m for m in sa.OPENCODE_ALLOWLIST)

    # All 6 allowed models pass
    for full in [
        "opencode-go/subq-savant-1.4-free",
        "opencode-go/deepseek-v4.1-flash",
        "opencode-go/mimo-flash",
        "opencode-go/minimax-m4",
        "opencode/deepseek-v4.1-flash-free",
        "opencode/subq-savant-1.4-free",
    ]:
        prov = full.split("/")[0]
        assert sa.check_opencode_allowlist(prov, full) is True

    # Non-opencode models are unaffected
    assert sa.check_opencode_allowlist("kilo", "kilo-auto/free") is True
    assert sa.check_opencode_allowlist("copilot", "gpt-4.1") is True

    # Refused models error + log, and spawn_agent refuses without launching
    bad_models = [
        ("opencode-go", "opencode-go/claude-haiku-5-5"),
        ("opencode", "opencode/claude-sonnet-5-5"),
        ("opencode-go", "opencode-go/kimi-k3"),
        ("opencode-go", "opencode-go/gpt-5.6-luna"),
        ("opencode-go", "opencode-go/deepseek-v4-pro"),
        ("opencode-go", "opencode-go/deepseek-v4.1-flash-ultra-fast"),
        ("opencode", "opencode/mimo-flash"),
    ]
    with tempfile.TemporaryDirectory() as tmp:
        orig_log = sa.LOG_FILE
        sa.LOG_FILE = Path(tmp) / "spawn_auto.log"
        try:
            args = MagicMock(group="snn", name="t", role="worker", task_file="/tmp/t.md", parent="lead", folder=None, safe=False)
            for prov, bad in bad_models:
                err = io.StringIO()
                with redirect_stderr(err), patch("subprocess.run") as mock_run:
                    rc = sa.spawn_agent(args, prov, bad)
                assert rc == 1, f"expected refusal for {bad}"
                assert "refused opencode model" in err.getvalue()
                assert not mock_run.called
            log_text = sa.LOG_FILE.read_text()
            for _, bad in bad_models:
                assert f"ERROR refused opencode model {bad}" in log_text
        finally:
            sa.LOG_FILE = orig_log

    print("✓ test_opencode_go_allowlist passed")


def test_score_formula():
    """Test quota score formula: (1 - used/100) / hours_until_reset."""
    # Test basic score calculation
    rows = {
        "test bucket": {"used": 50.0, "api_reset": "2026-12-18T00:00:00+00:00"},
    }
    # Mock hours_until to return 24 hours
    with patch.object(sa, 'hours_until', return_value=24.0):
        scores = sa.compute_scores(rows)
        # 50% left / 24 hours = 0.5/24 = 0.020833
        expected = 0.5 / 24.0
        assert abs(scores["test bucket"] - expected) < 0.001
    
    # Test opencode_go min of weekly and monthly
    rows = {
        "opencode_go": {
            "weekly": {"used": 80.0, "api_reset": "2026-12-18T00:00:00+00:00"},
            "monthly": {"used": 40.0, "api_reset": "2027-01-15T00:00:00+00:00"},
        }
    }
    with patch.object(sa, 'hours_until', side_effect=[24.0, 720.0]):  # weekly=24h, monthly=720h
        scores = sa.compute_scores(rows)
        # weekly: 20% left / 24h = 0.00833
        # monthly: 60% left / 720h = 0.00083
        # min = 0.00083
        expected = min(0.2/24.0, 0.6/720.0)
        assert abs(scores["opencode_go"] - expected) < 0.0001
    
    print("✓ test_score_formula passed")


def test_stale_quota_falls_back():
    """Test that quota >20 min old falls back to curl/claude_usage.sh."""
    # Create a fake old quota log
    log_file = sa.QUOTA_LOG
    backup = None
    if log_file.exists():
        backup = log_file.read_text()
    
    try:
        # Write old log (>20 min)
        old_time = (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()
        log_file.write_text(json.dumps({"t": old_time, "rows": {"old bucket": {"used": 10.0, "api_reset": "2026-12-18T00:00:00+00:00"}}}))
        
        # Mock collector as dead
        pid_file = sa.COMM / "quota" / "collect.pid"
        pid_backup = None
        if pid_file.exists():
            pid_backup = pid_file.read_text()
        pid_file.write_text("999999")  # non-existent PID
        
        # Should return None (fallback)
        rows = sa.get_quota_from_log()
        assert rows is None, "Should return None for stale log"
        
        print("✓ test_stale_quota_falls_back passed")
    finally:
        if backup:
            log_file.write_text(backup)
        else:
            log_file.unlink(missing_ok=True)


def test_burning_penalty():
    """Test that BURNING buckets get 0.5x penalty."""
    # Mock rates_module to return burning for a bucket
    mock_rates = MagicMock()
    mock_rates.compute_all_rates.return_value = {
        "burning bucket": {"burning": True, "used_now": 90.0},
        "normal bucket": {"burning": False, "used_now": 50.0},
    }
    
    with patch.object(sa, 'rates_module', mock_rates):
        rows = {
            "burning bucket": {"used": 90.0, "api_reset": "2026-12-18T00:00:00+00:00"},
            "normal bucket": {"used": 50.0, "api_reset": "2026-12-18T00:00:00+00:00"},
        }
        with patch.object(sa, 'hours_until', return_value=24.0):
            scores = sa.compute_scores(rows)
            # Both have 10% and 50% left respectively, same hours
            # burning should be 0.5 * normal_score
            normal_score = 0.5 / 24.0
            burning_score = 0.1 / 24.0 * 0.5  # penalty applied
            assert abs(scores["normal bucket"] - normal_score) < 0.001
            assert abs(scores["burning bucket"] - burning_score) < 0.001
    
    print("✓ test_burning_penalty passed")


def test_dry_run_worker():
    """Test dry-run output for worker."""
    args = MagicMock()
    args.group = "snn"
    args.name = "test"
    args.role = "worker"
    args.task_file = "/tmp/task.md"
    args.parent = "lead"
    args.folder = None
    args.safe = False
    
    with patch.object(sa, 'probe_model', return_value=True):
        result = sa.run_worker(args, dry_run=True, explain=True)
        assert result == 0
    
    print("✓ test_dry_run_worker passed")


def test_dry_run_sublead():
    """Test dry-run output for sublead."""
    # Reset round-robin
    sa.write_rr({"index": 0})
    
    args = MagicMock()
    args.group = "snn"
    args.name = "test"
    args.role = "sublead"
    args.task_file = "/tmp/task.md"
    args.parent = "lead"
    args.folder = None
    args.safe = False
    
    with patch.object(sa, 'probe_model', return_value=True):
        with patch.object(sa, 'get_quota_scores', return_value={
            "opencode_go": 0.01,
            "claude Weekly": 0.01,
            "agy Gemini Models · Weekly": 0.01,
        }):
            result = sa.run_sublead(args, dry_run=True, explain=True)
            assert result == 0
    
    print("✓ test_dry_run_sublead passed")


def test_dry_run_pick_lead():
    """Test dry-run output for pick-lead."""
    with patch.object(sa, 'get_quota_scores', return_value={
        "opencode_go": 0.01,
        "claude Weekly": 0.02,
        "agy Gemini Models · Weekly": 0.005,
    }):
        result = sa.run_pick_lead(dry_run=True, explain=True)
        assert result == 0
    
    print("✓ test_dry_run_pick_lead passed")


def test_log_choice():
    """Test that choices are logged to spawn_auto.log."""
    log_file = sa.LOG_FILE
    backup = None
    if log_file.exists():
        backup = log_file.read_text()
    
    try:
        sa.log_choice("test message")
        content = log_file.read_text()
        assert "test message" in content
        print("✓ test_log_choice passed")
    finally:
        if backup:
            log_file.write_text(backup)
        else:
            log_file.unlink(missing_ok=True)


def test_health_skip_after_two_fails():
    """Test that a model with 2 recent fails is skipped in the worker chain."""
    now = time.time()
    with tempfile.TemporaryDirectory() as tmp:
        health_file = Path(tmp) / "spawn_health.json"
        first_model = sa.WORKER_FREE_MODELS[0][1]
        sa.report_fail(first_model, health_file=health_file, now=now - 100)
        sa.report_fail(first_model, health_file=health_file, now=now - 50)
        assert sa.is_unhealthy(first_model, health_file=health_file, now=now) is True

        probed = []
        def mock_probe(provider, model, timeout=60):
            probed.append(model)
            return True

        with patch.object(sa, 'HEALTH_FILE', health_file):
            with patch.object(sa, 'probe_model', side_effect=mock_probe):
                with patch.object(sa, 'spawn_agent', return_value=0) as mock_spawn:
                    args = MagicMock()
                    args.group = "snn"
                    args.name = "test"
                    args.role = "worker"
                    args.task_file = "/tmp/task.md"
                    args.parent = "lead"
                    args.folder = None
                    args.safe = False

                    result = sa.run_worker(args, dry_run=False)
                    assert result == 0
                    # Unhealthy model must never be probed
                    assert first_model not in probed
                    mock_spawn.assert_called_once()
                    call_args = mock_spawn.call_args[0]
                    assert call_args[2] == sa.WORKER_FREE_MODELS[1][1]

    print("✓ test_health_skip_after_two_fails passed")


def test_health_old_fails_expire():
    """Test that fails older than the 7200 s window no longer mark a model unhealthy."""
    now = time.time()
    with tempfile.TemporaryDirectory() as tmp:
        health_file = Path(tmp) / "spawn_health.json"
        model = "some/model"
        sa.report_fail(model, health_file=health_file, now=now - 9000)
        sa.report_fail(model, health_file=health_file, now=now - 8000)
        assert sa.is_unhealthy(model, health_file=health_file, now=now) is False
        # A fresh fail within the window still counts
        sa.report_fail(model, health_file=health_file, now=now - 10)
        assert sa.is_unhealthy(model, health_file=health_file, now=now) is False
        sa.report_fail(model, health_file=health_file, now=now)
        assert sa.is_unhealthy(model, health_file=health_file, now=now) is True

    print("✓ test_health_old_fails_expire passed")


def test_watchdog_registration_and_rotation():
    """Test spawn_auto registers for watchdog, --skip-provider rotates, and watchdog.respawn reports fail + rotates."""
    import importlib.util
    from types import SimpleNamespace
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        orig_reg = sa.REGISTRY_FILE
        orig_log = sa.LOG_FILE
        sa.REGISTRY_FILE = tmp_path / "spawn_registry.jsonl"
        sa.LOG_FILE = tmp_path / "spawn_auto.log"
        try:
            # 1. spawn_agent writes one registry entry with provider+model and passes SPAWN_NOREG=1 to child
            args = SimpleNamespace(
                group="snn", name="w1", role="worker", task_file="/tmp/t.md",
                parent="lead", folder="/tmp", safe=False, skip_provider=[]
            )
            with patch("subprocess.run") as mock_run:
                rc = sa.spawn_agent(args, "opencode-go", "opencode-go/subq-savant-1.4-free")
            assert rc == 0
            herdr = mock_run.call_args[0][0]
            assert herdr[:3] == ["herdr-app", "do", "space.new"]
            argv = json.loads(herdr[herdr.index("--argv") + 1])
            assert argv[:5] == ["pi", "--provider", "opencode-go", "--model", "opencode-go/subq-savant-1.4-free"]
            assert argv[argv.index("--tools") + 1] == sa.FULL_TOOLS
            rows = [json.loads(l) for l in sa.REGISTRY_FILE.read_text().splitlines()]
            assert len(rows) == 1
            assert rows[0]["spawner"] == "spawn_auto.py"
            assert rows[0]["provider"] == "opencode-go"
            assert rows[0]["model"] == "opencode-go/subq-savant-1.4-free"
            assert rows[0]["argv"][1] == "w1"

            # 2. --skip-provider rotates worker to next provider
            args2 = SimpleNamespace(
                group="snn", name="w1r1", role="worker", task_file="/tmp/t.md",
                parent="lead", folder=None, safe=False, skip_provider=["opencode-go"]
            )
            chosen = []
            with patch.object(sa, "is_unhealthy", return_value=False):
                with patch.object(sa, "probe_model", return_value=True):
                    with patch.object(sa, "spawn_agent", side_effect=lambda a, p, m: (chosen.append((p, m)), 0)[1]):
                        rc = sa.run_worker(args2)
            assert rc == 0
            assert chosen == [("opencode", "opencode/deepseek-v4.1-flash-free")]

            # 3. watchdog.respawn calls spawn_auto --report-fail and respawns via spawn_auto with --skip-provider
            spec = importlib.util.spec_from_file_location("watchdog", sa.HERE / "watchdog.py")
            wd = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(wd)
            orig_root = wd.ROOT
            wd.ROOT = str(tmp_path)
            (tmp_path / "tasks").mkdir()
            task_f = tmp_path / "tasks" / "t.md"
            task_f.write_text("Step 1: hi\n")
            rows[0]["argv"][rows[0]["argv"].index("--task-file") + 1] = str(task_f)
            sa.REGISTRY_FILE.write_text(json.dumps(rows[0]) + "\n")
            calls = []
            try:
                with patch.object(wd, "sh") as mock_sh, patch.object(wd, "alert"), \
                     patch.object(wd.subprocess, "run", side_effect=lambda cmd, **kw: calls.append(cmd)):
                    wd.respawn("w1", "t99")
            finally:
                wd.ROOT = orig_root
            assert mock_sh.called and "hc kill t99" in mock_sh.call_args[0][0]
            assert len(calls) == 2
            assert calls[0][1].endswith("spawn_auto.py") and "--report-fail" in calls[0] and "opencode-go/subq-savant-1.4-free" in calls[0]
            assert calls[1][1].endswith("spawn_auto.py") and "w1r1" in calls[1]
            assert "--skip-provider" in calls[1] and calls[1][calls[1].index("--skip-provider") + 1] == "opencode-go"
        finally:
            sa.REGISTRY_FILE = orig_reg
            sa.LOG_FILE = orig_log

    print("✓ test_watchdog_registration_and_rotation passed")


def test_forced_model():
    """Test --model lead override: parses aliases/thinking, bypasses free chain+allowlist, logs 'forced by lead', sets prompt+watchdog."""
    from types import SimpleNamespace

    assert sa.parse_forced_model("anthropic/claude-haiku-5-5:low") == ("anthropic", "claude-haiku-5-5", "low")
    assert sa.parse_forced_model("claude code haiku low") == ("anthropic", "claude-haiku-5-5", "low")
    assert sa.parse_forced_model("claude/haiku:low") == ("anthropic", "claude-haiku-5-5", "low")
    assert sa.parse_forced_model("claude-haiku-5-5", "low") == ("anthropic", "claude-haiku-5-5", "low")
    assert sa.parse_forced_model("opencode-go/deepseek-v4-pro") == ("opencode-go", "deepseek-v4-pro", None)
    assert sa.parse_forced_model("kilo/nvidia/nemotron-3-ultra-550b-a55b:free") == ("kilo", "nvidia/nemotron-3-ultra-550b-a55b:free", None)
    assert sa.parse_forced_model("agy/gemini-3.5-flash") == ("agy", "gemini-3.5-flash", None)
    assert sa.parse_forced_model("gemini-3.5-flash") == ("agy", "gemini-3.5-flash", None)
    assert sa.parse_forced_model("gemini-3.5-flash:low") == ("agy", "gemini-3.5-flash", "low")

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        orig_reg, orig_log = sa.REGISTRY_FILE, sa.LOG_FILE
        sa.REGISTRY_FILE = tmp_path / "spawn_registry.jsonl"
        sa.LOG_FILE = tmp_path / "spawn_auto.log"
        try:
            # Forced haiku low: bypasses probe_model, passes --thinking low, rules/one-step prompt, pi-<name>, registry row
            args = SimpleNamespace(
                group="snn", name="fh1", role="worker", task_file="/tmp/t.md",
                parent="lead", folder="/tmp", safe=False, skip_provider=[],
                model="opencode-go/deepseek-v4.1-flash:low", thinking=None,
            )
            calls = []
            def fake_run(cmd, **kw):
                calls.append(cmd)
                return MagicMock(returncode=0, stdout='{"address":"t99"}', stderr="")
            with patch.object(sa, "probe_model", side_effect=AssertionError("must not probe when forced")), \
                 patch("subprocess.run", side_effect=fake_run):
                rc = sa.run_forced(args)
            assert rc == 0
            assert "forced by lead: opencode-go/deepseek-v4.1-flash:low" in sa.LOG_FILE.read_text()
            assert len(calls) == 2  # chat.py register + herdr-app space.new
            assert calls[0][2] == "register" and "opencode-go/deepseek-v4.1-flash:low" in calls[0]
            herdr_cmd = calls[1]
            assert "--name" in herdr_cmd and herdr_cmd[herdr_cmd.index("--name") + 1] == "pi-fh1"
            pi_argv = json.loads(herdr_cmd[herdr_cmd.index("--argv") + 1])
            assert pi_argv[:6] == ["pi", "--provider", "opencode-go", "--model", "deepseek-v4.1-flash", "--name"]
            assert "--thinking" in pi_argv and pi_argv[pi_argv.index("--thinking") + 1] == "low"
            assert pi_argv[pi_argv.index("--tools") + 1] == sa.FULL_TOOLS
            prompt = pi_argv[-1]
            assert "One-step rule" in prompt and "~/.pi/agent/AGENTS.md" in prompt and "never poll" in prompt
            rows = [json.loads(l) for l in sa.REGISTRY_FILE.read_text().splitlines()]
            assert len(rows) == 1 and rows[0]["provider"] == "opencode-go" and rows[0]["model"] == "opencode-go/deepseek-v4.1-flash:low"

            # Forced model outside the worker allowlist is refused
            args_pro = SimpleNamespace(
                group="snn", name="fp1", role="worker", task_file="/tmp/t.md",
                parent="lead", folder="/tmp", safe=False, skip_provider=[],
                model="opencode-go/deepseek-v4-pro", thinking=None,
            )
            with patch("subprocess.run", side_effect=fake_run):
                rc2 = sa.run_forced(args_pro)
            assert rc2 == 1
            assert "refused forced model opencode-go/deepseek-v4-pro" in sa.LOG_FILE.read_text()
        finally:
            sa.REGISTRY_FILE, sa.LOG_FILE = orig_reg, orig_log

    print("✓ test_forced_model passed")


def test_pre_spawn_gate():
    import tempfile, os
    from pathlib import Path
    # PAUSED
    with tempfile.TemporaryDirectory() as tmp:
        comm = Path(tmp)
        paused = comm/'PAUSED'
        paused.touch()
        class Args:
            name = 'x'
            task_file = str(comm/'t.md')
        Path(Args.task_file).write_text('# STEP One')
        # AGENTS.md links in a temp HOME, never the real ~
        home = comm/'home'
        for p in [home/".pi"/"agent"/"AGENTS.md", home/".config"/"opencode"/"AGENTS.md", home/".claude"/"CLAUDE.md", home/".gemini"/"GEMINI.md"]:
            p.parent.mkdir(parents=True, exist_ok=True); p.symlink_to('/dev/null')
        # Blocked unless test agent
        Args.name = 'x'
        os.environ.pop('SPAWN_ALLOW_PAUSED', None)  # Ensure not set
        with patch.object(sa, 'COMM', comm), patch("pathlib.Path.home", return_value=home):
            try:
                sa.pre_spawn_gate(Args)
            except SystemExit as e:
                pass  # ok
            else:
                assert False, 'should block on PAUSED'
            # Allowed for test*
            Args.name = 'test_z'
            try:
                sa.pre_spawn_gate(Args)
            except SystemExit:
                assert False, 'should not block for test'
    # Missing/empty task file
    with tempfile.TemporaryDirectory() as tmp:
        comm = Path(tmp)
        class Args:
            name = 'test_ok'
            task_file = str(comm/'nope.md')
        try:
            sa.pre_spawn_gate(Args)
        except SystemExit as e:
            assert e.code == 1
        else:
            assert False, 'should block if task file missing'
        Path(Args.task_file).write_text('')
        try:
            sa.pre_spawn_gate(Args)
        except SystemExit as e:
            assert e.code == 1
        else:
            assert False, 'should block if task file empty'
    # Broken symlink
    with tempfile.TemporaryDirectory() as tmp:
        broken = Path(tmp)/'broken'
        broken.symlink_to('nada')
        Path(tmp+'/t.md').write_text('# STEP\nDo thing')
        class Args:
            name = 'test_ok'
            task_file = tmp+'/t.md'
        with patch("pathlib.Path.home", return_value=Path(tmp)):
            for p in [Path(tmp)/".pi"/"agent"/"AGENTS.md", Path(tmp)/".config"/"opencode"/"AGENTS.md", Path(tmp)/".claude"/"CLAUDE.md", Path(tmp)/".gemini"/"GEMINI.md"]:
                p.parent.mkdir(parents=True, exist_ok=True); p.symlink_to(broken)
            try:
                sa.pre_spawn_gate(Args)
            except SystemExit as e:
                assert e.code == 1
            else:
                assert False, 'should block if agents symlink broken'
    # Multi-STEP
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp+'/t.md')
        f.write_text('# STEP\nSomething\n## STEP again\n')
        class Args:
            name = 'test_ok'
            task_file = str(f)
        home = Path(tmp)/'home'
        for p in [home/".pi"/"agent"/"AGENTS.md", home/".config"/"opencode"/"AGENTS.md", home/".claude"/"CLAUDE.md", home/".gemini"/"GEMINI.md"]:
            p.parent.mkdir(parents=True, exist_ok=True); p.symlink_to('/dev/null')
        with patch("pathlib.Path.home", return_value=home):
            try:
                sa.pre_spawn_gate(Args)
            except SystemExit as e:
                assert e.code == 1
            else:
                assert False, 'should block if STEP>1'
    print('✓ test_pre_spawn_gate passed')

def test_pi_argv_tools_and_providers():
    """Every spawn is pi with an explicit provider, model and --tools; --safe is read-only."""
    import contextlib, io
    from types import SimpleNamespace

    base = dict(group="snn", name="t1", role="worker", task_file="/tmp/task.md", parent="lead", folder=None, safe=False)
    args = SimpleNamespace(**base, skip_provider=[])
    for provider in sorted(sa.PI_PROVIDERS - {"antigravity"}):
        argv = sa.build_pi_argv(args, provider, f"{provider}/x")
        assert argv[:5] == ["pi", "--provider", provider, "--model", f"{provider}/x"], argv[:5]
        assert argv[argv.index("--tools") + 1] == sa.FULL_TOOLS
        assert argv[argv.index("--thinking") + 1] == "off"
        assert "graphify query" in argv[-1] and "after 25 tool calls" in argv[-1]
    # agy maps to pi's antigravity provider and gets ~/.gemini/bin on PATH via env
    for name in ("agy", "gemini"):
        argv = sa.build_pi_argv(args, name, "gemini-3.5-flash")
        assert argv[0] == "/usr/bin/env" and argv[1].startswith("PATH=" + sa.AGY_BIN + os.pathsep)
        assert argv[2:7] == ["pi", "--provider", "antigravity", "--model", "gemini-3.5-flash"]
        assert argv[argv.index("--tools") + 1] == sa.FULL_TOOLS
    assert "gemini-3.5-flash" in sa.AGY_MODELS
    safe = SimpleNamespace(**{**base, "safe": True}, skip_provider=[])
    argv = sa.build_pi_argv(safe, "opencode-go", "opencode-go/x")
    assert argv[argv.index("--tools") + 1] == sa.SAFE_TOOLS
    assert "after 12 tool calls" in argv[-1]
    assert sa.build_pi_argv(args, "pi", "anthropic/x")[1:3] == ["--provider", "anthropic"]
    # antigravity probe: extensions stay on (provider lives in one) and PATH includes agy
    with patch.object(sa.subprocess, "run") as mock_run:
        mock_run.return_value = SimpleNamespace(stdout="OK", stderr="", returncode=0)
        assert sa.probe_model("agy", "gemini-3.5-flash") is True
        cmd = mock_run.call_args[0][0]
        assert "--no-extensions" not in cmd and cmd[cmd.index("--provider") + 1] == "antigravity"
        assert mock_run.call_args.kwargs["env"]["PATH"].startswith(sa.AGY_BIN + os.pathsep)
    with patch.object(sa.subprocess, "run") as mock_run:
        assert sa.probe_model("not-a-provider", "x") is False
    assert not mock_run.called

    # worker and sublead dry-runs print the same explicit argv
    for fn in (sa.run_worker, sa.run_sublead):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), patch.object(sa, "probe_model", return_value=True), \
             patch.object(sa, "get_quota_scores", return_value={k: 0.01 for k in ("opencode_go", "claude Weekly", "agy Gemini Models · Weekly")}):
            assert fn(args, dry_run=True, explain=False) == 0
        line = next(l for l in out.getvalue().splitlines() if l.startswith("DRY-RUN argv: "))
        argv = json.loads(line.split("DRY-RUN argv: ", 1)[1])
        assert argv[0] == "pi" and "--tools" in argv and argv[argv.index("--tools") + 1] == sa.FULL_TOOLS

    print("✓ test_pi_argv_tools_and_providers passed")

def test_slim_worker_argv():
    """Slim workers drop skills/context files/MCP/extensions; antigravity keeps extensions."""
    from types import SimpleNamespace
    base = dict(group="snn", name="t1", role="worker", task_file="/tmp/task.md", parent="lead", folder=None, safe=False, skip_provider=[])
    slim = sa.build_pi_argv(SimpleNamespace(**base, slim=True), "opencode-go", "opencode-go/x")
    assert all(f in slim for f in sa.SLIM_FLAGS), slim
    assert "after 25 tool calls" in slim[-1] and "graphify query" in slim[-1]
    full = sa.build_pi_argv(SimpleNamespace(**base, slim=False), "opencode-go", "opencode-go/x")
    assert not any(f in full for f in sa.SLIM_FLAGS)
    agy = sa.build_pi_argv(SimpleNamespace(**base, slim=True), "agy", "gemini-3.5-flash")
    assert "--no-extensions" not in agy and "--no-skills" in agy
    print("✓ test_slim_worker_argv passed")


if __name__ == "__main__":
    print("Running spawn_auto tests...\n")
    test_pre_spawn_gate()
    test_round_robin_rotates()
    test_worker_fallback_order()
    test_opencode_go_allowlist()
    test_score_formula()
    test_stale_quota_falls_back()
    test_burning_penalty()
    test_dry_run_worker()
    test_dry_run_sublead()
    test_dry_run_pick_lead()
    test_pi_argv_tools_and_providers()
    test_slim_worker_argv()
    test_log_choice()
    test_health_skip_after_two_fails()
    test_health_old_fails_expire()
    test_watchdog_registration_and_rotation()
    test_forced_model()
    print("\n✓ All tests passed!")
