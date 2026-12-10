"""FEAT-039: supervisión externa. Solo texto de unidades y latidos falsos; sin systemd, red ni bot."""
import importlib.util
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
UNITS = ROOT / "deploy/systemd/user"
SCRIPT = ROOT / "scripts/heartbeat_watch.py"
spec = importlib.util.spec_from_file_location("heartbeat_watch", SCRIPT)
hw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hw)

NOW = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc).timestamp()


def _ts(offset: float) -> str:
    return datetime.fromtimestamp(NOW + offset, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _hb(tmp_path, body, raw=None):
    p = tmp_path / "heartbeat.json"
    p.write_text(raw if raw is not None else json.dumps(body))
    return p


def _unit(name):
    return (UNITS / name).read_text()


# ------------------------------------------------------------------ unidad (AC-039-1)
def test_service_unit_contract():
    t = _unit("swingpilot-paper.service")
    assert "python -m swingpilot paper run" in t
    assert re.search(r"^Restart=on-failure$", t, re.M)
    assert "--env-file %h/.config/swingpilot/paper.env" in t
    assert re.search(r"^RestartPreventExitStatus=2 3$", t, re.M)       # sin reintento con candado retenido / config
    assert int(re.search(r"^RestartSec=(\d+)", t, re.M).group(1)) >= 30
    assert int(re.search(r"^StartLimitBurst=(\d+)", t, re.M).group(1)) <= 5
    assert "WantedBy=default.target" in t
    for forbidden in ("graphical", "DISPLAY", "TELEGRAM", "TOKEN", "confirm_startup", "ExecStartPre"):
        assert forbidden not in t
    assert t.count("ExecStart=") == 1
    # única variable permitida: la ruta del paquete (src/ no está instalado en .venv)
    assert re.findall(r"^Environment.*$", t, re.M) == ["Environment=PYTHONPATH=%h/SwingPilot/src"]


def test_service_unit_command_starts_with_unit_environment(tmp_path):
    t = _unit("swingpilot-paper.service").replace("\\\n", " ")

    def to_repo(value):
        return value.replace("%h/SwingPilot", str(ROOT))

    env = {"PATH": os.defpath, "HOME": str(tmp_path)}
    env.update(to_repo(v).split("=", 1) for v in re.findall(r"^Environment=(.+)$", t, re.M))
    cwd = to_repo(re.search(r"^WorkingDirectory=(.+)$", t, re.M).group(1))
    cmd = re.search(r"^ExecStart=(.+)$", t, re.M).group(1).split()
    args = cmd[1:cmd.index("run") + 1]
    r = subprocess.run([sys.executable, *args, "--help"], cwd=cwd, env=env,
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr


def test_units_have_no_secret_like_values():
    for f in UNITS.iterdir():
        assert not re.search(r"\d{6,}:[A-Za-z0-9_-]{20,}", f.read_text())      # forma de token de bot


def test_watch_units():
    assert "Type=oneshot" in _unit("swingpilot-heartbeat-watch.service")
    assert "heartbeat_watch.py" in _unit("swingpilot-heartbeat-watch.service")
    assert "OnUnitActiveSec" in _unit("swingpilot-heartbeat-watch.timer")
    assert "graphical" not in _unit("swingpilot-heartbeat-watch.timer")
    assert "OnUnitInactiveSec=60s" in _unit("swingpilot-heartbeat-watch.timer")   # sigue tras un oneshot fallido


def test_unit_threshold_matches_watcher_defaults():
    t = _unit("swingpilot-heartbeat-watch.service")
    interval = float(re.search(r"--interval (\S+)", t).group(1))
    stale = float(re.search(r"--stale-after (\S+)", t).group(1))
    assert stale > interval + hw.POLL_S + hw.HTTP_S
    assert f"--interval {interval:g}" in _unit("swingpilot-paper.service")
    assert hw.DEFAULT_STALE_AFTER > hw.DEFAULT_INTERVAL + hw.POLL_S + hw.HTTP_S


# ------------------------------------------------------------------ vigilante
def test_fresh_heartbeat_is_alive(tmp_path):
    p = _hb(tmp_path, {"timestamp_utc": _ts(-10), "state": "RUNNING", "iteration": 4})
    assert hw.evaluate(p, NOW, 120)[0] is True


def test_boundary_and_stale(tmp_path):
    assert hw.evaluate(_hb(tmp_path, {"timestamp_utc": _ts(-120), "state": "X", "iteration": 1}), NOW, 120)[0]
    assert not hw.evaluate(_hb(tmp_path, {"timestamp_utc": _ts(-121), "state": "X", "iteration": 1}), NOW, 120)[0]


@pytest.mark.parametrize("raw", [
    "", "no json", "[]", "{}", "NaN", '{"timestamp_utc": NaN, "state": "X", "iteration": 1}',
    '{"timestamp_utc": "2026-01-01T11:59:59Z", "state": "X", "iteration": NaN}',
    '{"timestamp_utc": "2026-01-01T11:59:59Z", "state": "X", "iteration": Infinity}',
    '{"timestamp_utc": "2026-01-01T11:59:59Z", "state": "X", "iteration": true}',
    '{"timestamp_utc": "2026-01-01T11:59:59Z", "state": "X", "iteration": -1}',
    '{"timestamp_utc": "2026-01-01T11:59:59Z", "state": 5, "iteration": 1}',
    '{"timestamp_utc": 1767268799, "state": "X", "iteration": 1}',
    '{"timestamp_utc": "ayer", "state": "X", "iteration": 1}',
    '{"state": "X", "iteration": 1}',
    '{"timestamp_utc": "9999-12-31T23:59:59Z", "state": "X", "iteration": 1}',   # futuro
    '{"timestamp_utc": "2026-01-01T11:59:59Z", "state": "STOPPED", "iteration": 1}',
    "x" * 5000,
])
def test_malformed_counts_as_stale(tmp_path, raw):
    assert hw.evaluate(_hb(tmp_path, None, raw), NOW, 120)[0] is False


def test_missing_unreadable_and_binary(tmp_path):
    assert not hw.evaluate(tmp_path / "nope.json", NOW, 120)[0]
    assert not hw.evaluate(tmp_path, NOW, 120)[0]                       # directorio
    p = tmp_path / "b.json"
    p.write_bytes(b"\xff\xfe\x00")
    assert not hw.evaluate(p, NOW, 120)[0]


def test_never_prints_file_content(tmp_path, capsys):
    secret = "123456:SECRET_TOKEN_VALUE_abcdefghijklmnop"
    p = _hb(tmp_path, {"timestamp_utc": secret, "state": secret, "iteration": 1})
    assert hw.main(["--heartbeat", str(p)], now=NOW) == hw.EXIT_STALE
    out = capsys.readouterr()
    assert "SECRET" not in out.out + out.err
    p = _hb(tmp_path, {"timestamp_utc": _ts(-500), "state": "S" + secret, "iteration": 1})
    hw.main(["--heartbeat", str(p)], now=NOW)
    assert "SECRET_TOKEN_VALUE_abcdefghijklmnop" not in capsys.readouterr().err


def test_threshold_must_exceed_interval_plus_poll_and_http(tmp_path):
    p = _hb(tmp_path, {"timestamp_utc": _ts(0), "state": "X", "iteration": 1})
    for bad in ("60", "30", "59.9"):                                    # interval 30 + 10 + 20 = 60
        assert hw.main(["--heartbeat", str(p), "--stale-after", bad], now=NOW) == hw.EXIT_USAGE
    assert hw.main(["--heartbeat", str(p), "--stale-after", "61"], now=NOW) == hw.EXIT_OK
    assert hw.main(["--heartbeat", str(p), "--stale-after", "nan"], now=NOW) == hw.EXIT_USAGE
    assert hw.main(["--heartbeat", str(p), "--stale-after", "inf"], now=NOW) == hw.EXIT_USAGE
    assert hw.main(["--heartbeat", str(p), "--stale-after", "-5"], now=NOW) == hw.EXIT_USAGE
    assert hw.main([], now=NOW) == hw.EXIT_USAGE


def test_subprocess_exit_codes(tmp_path):
    fresh = tmp_path / "hb.json"
    fresh.write_text(json.dumps({"timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                                 "state": "RUNNING", "iteration": 1}))
    run = lambda *a: subprocess.run([sys.executable, str(SCRIPT), *a], capture_output=True, text=True).returncode
    assert run("--heartbeat", str(fresh)) == 0
    assert run("--heartbeat", str(tmp_path / "ausente.json")) == 1
    assert run() == 2


def test_real_writer_format_is_accepted(tmp_path):
    from swingpilot.engines.paper_runner import Heartbeat
    p = tmp_path / "heartbeat.json"
    Heartbeat(p, lambda: datetime.fromtimestamp(NOW - 5, timezone.utc)).beat("RUNNING", 7)
    assert hw.evaluate(p, NOW, 120)[0] is True
    Heartbeat(p, lambda: datetime.fromtimestamp(NOW - 5, timezone.utc)).beat("STOPPED", 7)
    assert hw.evaluate(p, NOW, 120)[0] is False


def test_docs_exist_without_secrets():
    d = (ROOT / "docs/operacion/supervision-externa.md").read_text()
    for needle in ("Laptop B", "G7", "0600", "telegram_offset", "systemd", "confirm_startup"):
        assert needle in d
    assert not re.search(r"\d{6,}:[A-Za-z0-9_-]{20,}", d)
