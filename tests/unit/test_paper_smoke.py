"""FEAT-041: corrida de humo de Paper. Sin red: transporte y reloj sintéticos."""
import ast
import importlib.util
import json
import os
import sys
import urllib.error
import urllib.parse
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from swingpilot.market_data import fx_frequency as F
from swingpilot.market_data import paper_smoke as S

_spec = importlib.util.spec_from_file_location("paper_smoke_cli", ROOT / "scripts" / "paper_smoke.py")
CLI = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(CLI)

NOW = datetime(2026, 12, 9, 12, 0, 30, tzinfo=timezone.utc)
NOW_MS = int(NOW.timestamp() * 1000)
LOT = {"filterType": "LOT_SIZE", "stepSize": "0.00001000", "minQty": "0.00001000"}
NOTIONAL = {"filterType": "NOTIONAL", "minNotional": "5.00000000"}


class Fake:
    def __init__(self):
        self.urls = []
        self.fail = {}  # ruta -> excepción persistente
        self.ages_ms = {"BTCUSDT": 1000, "USDTMXN": 2000}
        self.filters = [LOT, NOTIONAL]

    def __call__(self, url):
        self.urls.append(url)
        u = urllib.parse.urlparse(url)
        q = dict(urllib.parse.parse_qsl(u.query))
        if u.path in self.fail:
            raise self.fail[u.path]
        if u.path == "/api/v3/time":
            return {"serverTime": NOW_MS}
        if u.path == "/api/v3/trades":
            price = {"BTCUSDT": "100000.10", "USDTMXN": "18.0000"}[q["symbol"]]
            return [{"price": price, "time": NOW_MS - self.ages_ms[q["symbol"]]}]
        assert u.path == "/api/v3/exchangeInfo"
        return {"symbols": [{"symbol": "BTCUSDT", "filters": self.filters}]}


def run(tmp_path, fake, *extra, clock=lambda: NOW):
    code = CLI.main(["--allow-network", "--out-dir", str(tmp_path), *extra],
                    inner_transport=fake, clock=clock, sleep=lambda s: None)
    (f,) = tmp_path.iterdir()  # solo el informe, nada más en --out-dir
    return code, json.loads(f.read_text())


def failed(report):
    return {c["name"] for c in report["checks"] if not c["passed"]}


# Reloj fijo salvo test_success_with_advancing_clock.
def test_success(tmp_path, monkeypatch, tmp_path_factory):
    data = tmp_path_factory.mktemp("data")
    monkeypatch.setattr(S.tempfile, "tempdir", str(data))
    fake = Fake()
    code, r = run(tmp_path, fake)
    assert code == 0 and r["result"] == "passed" and failed(r) == set()
    assert r["tool_version"] == S.TOOL_VERSION and r["run"]["stop_reason"] == "completed"
    assert r["run"]["start_utc"] and r["run"]["end_utc"]
    assert r["requests"]["made"] == len(fake.urls) == S.EXPECTED_GETS
    assert r["sources"]["price"]["value"] == "100000.10" and r["sources"]["price"]["age_s"] == 1.0
    assert r["sources"]["fx"]["age_s"] == 2.0 and r["sources"]["fx"]["limit_s"] == 300
    assert r["sources"]["fx"]["source_trade_time_utc"] == "2026-12-09T12:00:28.000Z"
    assert r["sources"]["filters"]["min_notional"] == "5.00000000"
    a = r["account"]
    assert D(a["cash_usdt"]) == D("166.66666666") and D(a["btc_total"]) == 0
    assert D(a["equity_mxn"]) == D("166.66666666") * D("18.0000")
    assert list(data.iterdir()) == []  # el directorio temporal se borra


@pytest.mark.parametrize("stale", [False, True])
def test_writes_only_inside_out_dir(tmp_path, monkeypatch, stale):
    monkeypatch.setattr(S.tempfile, "tempdir", str(tmp_path / "no" / "existe"))  # tmp del sistema inutilizable
    made = []
    real = S.tempfile.TemporaryDirectory

    def spy(*a, **k):
        d = real(*a, **k)
        made.append(Path(d.name))
        return d

    monkeypatch.setattr(S.tempfile, "TemporaryDirectory", spy)
    fake = Fake()
    if stale:
        fake.ages_ms["USDTMXN"] = 6 * 60_000  # falla dentro del directorio temporal
    out = tmp_path / "out"
    out.mkdir()
    code, r = run(out, fake)
    assert code == int(stale) and ("account_initialization" in failed(r)) is stale
    (made_dir,) = made
    assert made_dir.parent == out and not made_dir.exists()
    assert [p.name.startswith("paper_smoke_") for p in out.iterdir()] == [True]
    assert list(tmp_path.iterdir()) == [out]


@pytest.mark.parametrize("symbol,check", [("BTCUSDT", "price_read_and_fresh"), ("USDTMXN", "fx_read_and_fresh")])
def test_stale_quote_fails_closed(tmp_path, symbol, check):
    fake = Fake()
    fake.ages_ms[symbol] = 6 * 60_000
    code, r = run(tmp_path, fake)
    assert code == 1 and r["result"] == "failed" and check in failed(r)
    assert "vencido" in next(c["detail"] for c in r["checks"] if c["name"] == check)
    assert "account_valuation" in failed(r)
    if symbol == "USDTMXN":
        assert "account_initialization" in failed(r) and "cash_usdt" not in r["account"]


@pytest.mark.parametrize("filters", [
    [], [NOTIONAL], [LOT], [LOT, LOT, NOTIONAL], [{**LOT, "stepSize": "0"}, NOTIONAL],
    [LOT, {**NOTIONAL, "minNotional": "NaN"}], [LOT, {**NOTIONAL, "minNotional": 5.0}]])
def test_missing_or_invalid_filters_fail_closed(tmp_path, filters):
    fake = Fake()
    fake.filters = filters
    code, r = run(tmp_path, fake)
    assert code == 1 and failed(r) == {"filters_read_and_valid", "account_valuation"}
    assert "step_size" not in r["sources"]["filters"] and "equity_mxn" not in r["account"]


@pytest.mark.parametrize("status", [429, 418, 403])
def test_block_codes_stop_all_requests(tmp_path, status):
    fake = Fake()
    fake.fail["/api/v3/trades"] = urllib.error.HTTPError("u", status, "x", None, None)
    code, r = run(tmp_path, fake)
    assert code == 1 and r["run"]["stop_reason"] == "rate_limited"
    assert len(fake.urls) == r["requests"]["made"] == 1  # nada más se envía
    assert len(failed(r)) == 5 and "value" not in r["sources"]["price"]


@pytest.mark.parametrize("path", ["/api/v3/trades", "/api/v3/time", "/api/v3/exchangeInfo"])
def test_timeout_fails_closed_with_one_retry(tmp_path, path):
    fake = Fake()
    fake.fail[path] = TimeoutError("timed out")
    code, r = run(tmp_path, fake)
    assert code == 1 and "account_valuation" in failed(r)
    assert r["requests"]["made"] == len(fake.urls) <= S.DEFAULT_MAX_REQUESTS


def test_request_cap(tmp_path):
    fake = Fake()
    code, r = run(tmp_path, fake, "--max-requests", "3")
    assert code == 1 and r["run"]["stop_reason"] == "request_cap" and len(fake.urls) == 3


def test_refuses_without_allow_network(tmp_path, monkeypatch, capsys):
    def boom(*a, **k):
        raise AssertionError("no debe construirse nada")

    for name in ("BinancePublicClient", "PublicMarketSources", "_urllib_transport"):
        monkeypatch.setattr(CLI, name, boom)
    monkeypatch.setattr(S, "GuardedTransport", boom)
    assert CLI.main(["--out-dir", str(tmp_path / "o")], inner_transport=boom) == 2
    assert not (tmp_path / "o").exists() and "RECHAZADO" in capsys.readouterr().err


@pytest.mark.parametrize("value", ["0", str(S.HARD_MAX_REQUESTS + 1)])
def test_bad_cap_is_usage_error(tmp_path, value):
    fake = Fake()
    assert CLI.main(["--allow-network", "--out-dir", str(tmp_path / "o"), "--max-requests", value],
                    inner_transport=fake) == 2
    assert fake.urls == [] and not (tmp_path / "o").exists()


def test_allow_list_is_per_instance():
    sent = []
    smoke = F.GuardedTransport(sent.append, 5, endpoints=S.ENDPOINTS)
    freq = F.GuardedTransport(sent.append, 5)
    url = S.DEFAULT_BASE_URL + "/api/v3/exchangeInfo"
    smoke(url)
    with pytest.raises(F.DisallowedRequest):
        freq(url)
    with pytest.raises(F.DisallowedRequest):
        smoke(S.DEFAULT_BASE_URL + "/api/v3/klines")
    assert sent == [url] and "/api/v3/exchangeInfo" not in F.ENDPOINTS
    for bad in ((), ("/api/v3/account",), (*S.ENDPOINTS, "/api/v3/order"), "/api/v3/time"):
        with pytest.raises(ValueError):
            F.GuardedTransport(sent.append, 5, endpoints=bad)


def test_static_scan_tool_is_public_read_only():
    files = [ROOT / "src/swingpilot/market_data/paper_smoke.py", ROOT / "scripts/paper_smoke.py"]
    forbidden = ("swingpilot.security", "swingpilot.telegram", "swingpilot.execution", "swingpilot.engines",
                 "swingpilot.ai", "subprocess", "requests", "httpx", "socket", "ccxt", "binance", "os")
    for path in files:
        text = path.read_text()
        for node in ast.walk(ast.parse(text)):
            names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                     else [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
            for n in names:
                assert not any(n == f or n.startswith(f + ".") for f in forbidden), (path, n)
        low = text.lower()
        for token in ("api_key", "api_secret", "x-mbx-apikey", "listenkey", "/sapi", "/fapi", "/api/v3/order",
                      "/api/v3/account", "/api/v3/mytrades", "wss://", "https://", "\"post\"", "method=",
                      "environ", "getenv", ".env\"", "submit_", "fixtures"):
            assert token not in low, (path, token)
    assert S.ENDPOINTS == ("/api/v3/time", "/api/v3/trades", "/api/v3/exchangeInfo")


def test_success_with_advancing_clock(tmp_path):
    ticks = iter(range(1000))
    code, r = run(tmp_path, Fake(), clock=lambda: NOW + timedelta(milliseconds=next(ticks)))
    assert code == 0, r["checks"]


@pytest.mark.skipif(os.environ.get("SWINGPILOT_REAL_NETWORK_TESTS") != "1",
                    reason="red real solo con SWINGPILOT_REAL_NETWORK_TESTS=1 (DEC-055, tras QA)")
def test_real_network_smoke(tmp_path):
    assert CLI.main(["--allow-network", "--out-dir", str(tmp_path)]) in (0, 1)
