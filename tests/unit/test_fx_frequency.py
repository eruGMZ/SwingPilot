"""FEAT-040: medición de frecuencia de USDTMXN (AC-040-1..3). Sin red: transporte y reloj falsos."""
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
from swingpilot.market_data.binance_public import BinancePublicClient
from swingpilot.market_data.public_sources import PublicMarketSources
from swingpilot.paper import market
from swingpilot.paper.market import Quote
from swingpilot.risk.manager import RiskConfig
from swingpilot.risk.account import DataUnavailable

_spec = importlib.util.spec_from_file_location("fx_frequency_cli", ROOT / "scripts" / "fx_frequency.py")
CLI = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(CLI)

T0 = datetime(2026, 12, 9, 12, 0, 20, tzinfo=timezone.utc)
MIN = 60_000


class Clock:
    def __init__(self, t=T0):
        self.t = t

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += timedelta(seconds=s)


def ms(ts):
    return int(ts.timestamp() * 1000)


class Exchange:
    """Exchange falso. `trades(open_ms)` -> nº de operaciones por vela (None = ausente);
    `trade_age_ms` = antigüedad de la última operación respecto a serverTime; `early` = velas cerradas antes."""

    def __init__(self, clock, trades=lambda o: 5, close="17.50", trade_age_ms=2000, early=()):
        self.clock, self.trades, self.close, self.urls = clock, trades, close, []
        self.trade_age_ms, self.early = trade_age_ms, set(early)

    def __call__(self, url):
        self.urls.append(url)
        u = urllib.parse.urlparse(url)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        if u.path == "/api/v3/time":
            return {"serverTime": ms(self.clock())}
        if u.path == "/api/v3/trades":
            return [{"id": 1, "price": "17.40", "qty": "1", "time": ms(self.clock()) - self.trade_age_ms}]
        assert u.path == "/api/v3/klines"
        rows, o = [], int(q["startTime"])
        while o <= int(q["endTime"]):
            n = self.trades(o)
            if n is not None:
                closed = o + MIN - 2 if o in self.early else o + MIN - 1
                rows.append([o, "17", "18", "16", self.close, "1", closed, "1", n, "0", "0", "0"])
            o += MIN
        return rows


def run(transport, clock, samples=5, poll=60.0, max_requests=800, duration=10_000.0, sources=None):
    guard = F.GuardedTransport(transport, max_requests)
    src = sources or PublicMarketSources(BinancePublicClient(transport=guard), clock=clock, sleep=clock.sleep)
    rep = F.measure(src, guard=guard if sources is None else None, clock=clock, sleep=clock.sleep,
                    samples=samples, duration_s=duration, poll_s=poll)
    return rep, guard


def fis(rep):
    return rep["paths"]["fiscal_kline"]


def gate(rep):
    return rep["paths"]["risk_gate_trades"]


def test_normal_cadence_both_paths_reported_separately():
    c = Clock()
    rep, guard = run(Exchange(c), c, samples=5, poll=60.0)
    f, g = fis(rep), gate(rep)
    assert (f["summary"]["ok"], f["summary"]["failed"], g["summary"]["ok"], g["summary"]["failed"]) == (5, 0, 5, 0)
    assert all(x["path"] == F.PATH_KLINE for x in f["samples"])
    assert f["summary"]["path_counts"] == {F.PATH_KLINE: 5}
    assert all(x["path"] == F.PATH_TRADE for x in g["samples"])
    assert f["summary"]["inter_update_intervals_s"] == [60.0] * 4
    assert g["summary"]["inter_update_intervals_s"] == [60.0] * 4
    st = f["summary"]["interval_stats"]
    assert (st["count"], st["min_s"], st["median_s"], st["p95_s"], st["max_s"]) == (4, 60.0, 60.0, 60.0, 60.0)
    assert f["summary"]["stale_fraction"] == 0.0 and g["summary"]["stale_fraction"] == 0.0
    assert rep["requests"]["made"] == guard.requests == 20  # 4 GET por sondeo
    assert f["samples"][0]["source_time_utc"] == "2026-12-09T11:59:00.000Z" and f["samples"][0]["price"] == "17.50"
    assert g["samples"][0]["source_time_utc"] == "2026-12-09T12:00:18.000Z" and g["samples"][0]["price"] == "17.40"
    assert "ruta del libro fiscal" in f["label"] and "compuerta" in g["label"]


def test_report_metadata_limits_and_notes():
    c = Clock()
    rep, _ = run(Exchange(c), c, samples=2, poll=10.0)
    assert rep["schema"] == F.REPORT_SCHEMA and rep["tool_version"] == F.TOOL_VERSION
    assert rep["source"]["auth"] == "none" and rep["source"]["base_url"].startswith("https://")
    assert rep["run"]["start_utc"] <= rep["run"]["end_utc"]
    lim = rep["limits"]
    assert lim["fiscal_kline_max_age_s"] == market.MAX_AGE.total_seconds() == fis(rep)["limit_s"]
    assert lim["risk_gate_fx_max_age_s"] == RiskConfig().fx_max_age.total_seconds() == gate(rep)["limit_s"]
    assert lim["read_fx_max_age_s"] == market.MAX_AGE.total_seconds()
    assert lim["limits_differ"] == (market.MAX_AGE != RiskConfig().fx_max_age)
    assert "60-120" in rep["notes"]["receipt_age_bias"]
    for p in rep["paths"].values():
        assert "propietario" in p["comparison_to_current_limit"]["decision"]
    text = json.dumps(rep).lower()
    assert "apikey" not in text and "signature" not in text


def test_limits_differ_flag_when_risk_limit_differs(monkeypatch):
    monkeypatch.setattr(F, "RiskConfig", lambda: RiskConfig(fx_max_age=timedelta(minutes=2)))
    c = Clock()
    rep, _ = run(Exchange(c), c, samples=1)
    assert rep["limits"]["limits_differ"] is True and gate(rep)["limit_s"] == 120.0 and fis(rep)["limit_s"] == 300.0


def test_gate_path_reads_trades_and_stale_against_gate_limit():
    c = Clock()
    rep, _ = run(Exchange(c, trade_age_ms=400_000), c, samples=2, poll=60.0)
    g = gate(rep)
    assert g["summary"]["stale_fraction"] == 1.0 and g["samples"][0]["age_at_receipt_s"] > 300
    assert fis(rep)["summary"]["stale_fraction"] == 0.0  # la ruta de velas no depende de /trades


def test_fallback_to_previous_kline_is_labelled_and_gap_interval_measured():
    c = Clock()
    quiet = {ms(datetime(2026, 12, 9, 12, m, tzinfo=timezone.utc)) for m in (0, 1)}
    rep, _ = run(Exchange(c, trades=lambda o: 0 if o in quiet else 5), c, samples=4, poll=60.0)
    f = fis(rep)
    paths = [x["path"] for x in f["samples"]]
    assert paths[0] == F.PATH_KLINE and F.PATH_FALLBACK in paths
    assert f["summary"]["path_counts"][F.PATH_FALLBACK] >= 1 and max(f["summary"]["inter_update_intervals_s"]) > 60.0


def test_fallback_candle_old_by_receipt_but_not_stale_by_operation():
    c = Clock(datetime(2026, 12, 9, 12, 0, 55, tzinfo=timezone.utc))
    last = ms(datetime(2026, 12, 9, 11, 55, tzinfo=timezone.utc))
    rep, _ = run(Exchange(c, trades=lambda o: 5 if o <= last else 0), c, samples=1)
    s = fis(rep)["samples"][0]
    assert s["path"] == F.PATH_FALLBACK and s["operation_utc"] == "2026-12-09T11:59:00.000Z"
    assert s["age_vs_operation_s"] == 240.0 and s["age_at_receipt_s"] == 355.0
    assert s["older_than_limit"] is False and fis(rep)["summary"]["stale_fraction"] == 0.0


def test_gap_in_published_candles_is_failure_not_value():
    c = Clock()
    missing = ms(datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc))
    rep, _ = run(Exchange(c, trades=lambda o: None if o == missing else 5), c, samples=3, poll=60.0)
    f = fis(rep)
    assert f["summary"]["failed"] >= 1 and f["failures"][0]["kind"] == "data_unavailable"
    assert f["summary"]["ok"] + f["summary"]["failed"] == f["summary"]["attempted"] == 3


def test_no_trades_within_five_minutes_is_failure():
    c = Clock()
    rep, _ = run(Exchange(c, trades=lambda o: 0), c, samples=2, poll=60.0)
    f = fis(rep)
    assert f["summary"]["ok"] == 0 and f["summary"]["failed"] == 2
    assert {x["kind"] for x in f["failures"]} == {F.KIND_SOURCE_STALE} and f["summary"]["source_stale_failures"] == 2
    st = f["summary"]["interval_stats"]
    assert st["count"] == 0 and st["median_s"] is None and st["max_s"] is None
    assert f["summary"]["stale_fraction"] is None
    assert f["comparison_to_current_limit"]["max_interval_exceeds_limit"] is None
    assert gate(rep)["summary"]["ok"] == 2


def test_early_close_candle_classified():
    c = Clock()
    op = ms(datetime(2026, 12, 9, 11, 59, tzinfo=timezone.utc))
    rep, _ = run(Exchange(c, early=[op]), c, samples=1)
    assert fis(rep)["failures"][0]["kind"] == "early_close_candle" and gate(rep)["summary"]["ok"] == 1


def test_timeout_error_counted_never_invented():
    c = Clock()

    def boom(url):
        raise TimeoutError("timed out")

    rep, guard = run(boom, c, samples=2, poll=60.0)
    for p in rep["paths"].values():
        assert p["summary"]["ok"] == 0 and p["summary"]["failed"] == 2 and p["samples"] == []
        assert all(f["kind"] == "data_unavailable" for f in p["failures"])
    assert guard.requests == 8  # 2 GET (con 1 reintento) por ruta y sondeo


@pytest.mark.parametrize("code", [429, 418, 403])
def test_stop_codes_stop_run_fail_closed_without_retry(code):
    c = Clock()
    calls = []

    def limited(url):
        calls.append(url)
        raise urllib.error.HTTPError(url, code, "x", {}, None)

    rep, guard = run(limited, c, samples=5, poll=60.0)
    assert rep["run"]["stop_reason"] == "rate_limited" and guard.limited_code == code
    assert len(calls) == 1 and fis(rep)["failures"][0]["kind"] == "rate_limited"
    assert gate(rep)["summary"]["attempted"] == 0


def test_request_cap_is_hard():
    c = Clock()
    ex = Exchange(c)
    rep, guard = run(ex, c, samples=50, poll=10.0, max_requests=5)
    assert guard.requests == 5 == len(ex.urls) and rep["run"]["stop_reason"] == "request_cap"
    assert rep["requests"]["cap"] == 5 and "request_cap" in {f["kind"] for p in rep["paths"].values() for f in p["failures"]}


def test_cap_hit_mid_retry():
    c = Clock()

    def flaky(url):
        raise urllib.error.URLError("transitorio")

    rep, guard = run(flaky, c, samples=3, max_requests=1)
    assert guard.requests == 1 and guard.cap_hit and rep["run"]["stop_reason"] == "request_cap"
    assert fis(rep)["failures"][0]["kind"] == "request_cap"


def test_duration_limit_stops_before_samples():
    c = Clock()
    rep, _ = run(Exchange(c), c, samples=100, poll=60.0, duration=150.0)
    assert rep["run"]["stop_reason"] == "duration_reached" and 2 <= fis(rep)["summary"]["attempted"] < 100


class FakeSources:
    """fiscal: lista de k (minutos antes de la operación) o excepción; gate: lista de (antigüedad s) o excepción."""

    def __init__(self, clock, fiscal=(), gate=()):
        self.clock, self.fiscal, self.gate = clock, list(fiscal), list(gate)

    def fx_usdt_mxn_at(self, op):
        it = self.fiscal.pop(0)
        if isinstance(it, BaseException):
            raise it
        return it(op) if callable(it) else Quote(D("17"), op - timedelta(minutes=it))

    def fx_usdt_mxn(self):
        it = self.gate.pop(0)
        if isinstance(it, BaseException):
            raise it
        return it(self.clock()) if callable(it) else Quote(D("17"), self.clock() - timedelta(seconds=it))


@pytest.mark.parametrize("bad", [D("NaN"), D("Infinity"), D("-1"), D("0"), None, 17.5])
def test_non_finite_negative_or_wrong_type_prices_are_failures(bad):
    c = Clock()
    src = FakeSources(c, [lambda op: Quote(bad, op)], [lambda now: Quote(bad, now)])
    rep, _ = run(None, c, samples=1, sources=src)
    for p in rep["paths"].values():
        assert p["summary"]["ok"] == 0 and p["failures"][0]["kind"] == "data_unavailable"


def test_future_naive_source_time_rejected_and_unexpected_errors_classified():
    c = Clock()
    fiscal = [lambda op: Quote(D("17"), op + timedelta(minutes=1)), lambda op: Quote(D("17"), op.replace(tzinfo=None)),
              RuntimeError("raro"), DataUnavailable("x")]
    gate_items = [lambda now: Quote(D("17"), now + timedelta(seconds=30))] + [DataUnavailable("x")] * 3
    rep, _ = run(None, c, samples=4, poll=10.0, sources=FakeSources(c, fiscal, gate_items))
    assert [f["kind"] for f in fis(rep)["failures"]] == ["data_unavailable", "data_unavailable", "unexpected",
                                                         "data_unavailable"]
    assert gate(rep)["summary"]["ok"] == 0 and gate(rep)["failures"][0]["kind"] == "data_unavailable"


def test_empty_klines_data_is_failure():
    c = Clock()

    def empty(url):
        if url.endswith("/time"):
            return {"serverTime": ms(c())}
        return [] if "klines" in url else [{"price": "17", "time": ms(c()) - 1000}]

    rep, _ = run(empty, c, samples=1)
    assert fis(rep)["summary"]["ok"] == 0 and fis(rep)["summary"]["failed"] == 1 and gate(rep)["summary"]["ok"] == 1


def test_outage_gap_is_not_attributed_to_source_but_real_gap_is():
    c = Clock()
    # fuente: ts = op0, FALLO, ts = op2 (=op0+120 s): intervalo NO observado
    outage = FakeSources(c, [0, DataUnavailable("caída"), 0], [1, 1, 1])
    rep, _ = run(None, c, samples=3, poll=60.0, sources=outage)
    s = fis(rep)["summary"]
    assert s["inter_update_intervals_s"] == [] and s["interval_stats"]["max_s"] is None
    assert s["unobserved_gaps"] == 1 and s["unobserved_gap_spans_s"] == [120.0] and s["unobserved_gap_max_s"] == 120.0
    assert s["unobserved_gap_details"][0]["failed_samples"] == 1
    # fuente: ts = op0, op0 (la vela no cambió: k=1), op2: intervalo real de 120 s sin fallos
    c2 = Clock()
    real = FakeSources(c2, [0, 1, 0], [1, 1, 1])
    rep2, _ = run(None, c2, samples=3, poll=60.0, sources=real)
    s2 = fis(rep2)["summary"]
    assert s2["inter_update_intervals_s"] == [120.0] and s2["unobserved_gaps"] == 0
    assert s2["interval_stats"]["max_s"] == 120.0


def test_time_going_backwards_is_failure_not_negative_interval():
    c = Clock()
    src = FakeSources(c, [0, 3], [1, 1])  # sondeo 2: ts = op1 - 3 min < op0
    rep, _ = run(None, c, samples=2, poll=60.0, sources=src)
    f = fis(rep)
    assert f["summary"]["inter_update_intervals_s"] == [] and f["summary"]["ok"] == 1 and f["summary"]["failed"] == 1
    assert "retrocede" in f["failures"][0]["message"]


def test_ctrl_c_returns_partial_report():
    c = Clock()
    src = FakeSources(c, [0, KeyboardInterrupt()], [1])
    rep, _ = run(None, c, samples=5, poll=60.0, sources=src)
    assert rep["run"]["stop_reason"] == "interrupted" and fis(rep)["summary"]["ok"] == 1


def test_stale_message_pinned_against_public_sources():
    src = (ROOT / "src/swingpilot/market_data/public_sources.py").read_text()
    assert f'DataUnavailable("{F.STALE_NO_TRADES_MESSAGE}")' in src  # si cambia, esta prueba falla


S = DataUnavailable(F.STALE_NO_TRADES_MESSAGE)


def test_gap_of_only_source_stale_failures_is_attributed_to_source():
    c = Clock()
    rep, _ = run(None, c, samples=3, poll=60.0, sources=FakeSources(c, [0, S, 0], [1, 1, 1]))
    f = fis(rep)["summary"]
    assert f["source_stale_gaps"] == 1 and f["source_stale_gap_spans_s"] == [120.0] and f["source_stale_gap_max_s"] == 120.0
    assert f["unobserved_gaps"] == 0 and f["inter_update_intervals_s"] == [] and f["source_stale_failures"] == 1
    cmp_ = fis(rep)["comparison_to_current_limit"]
    assert cmp_["source_stale_gap_exceeds_limit"] is False and cmp_["source_exceeds_limit"] is False
    assert cmp_["source_staleness_visible_only_as_failures"] is True
    assert gate(rep)["comparison_to_current_limit"]["source_staleness_visible_only_as_failures"] is False


def test_mixed_failures_span_stays_unobserved():
    c = Clock()
    src = FakeSources(c, [0, S, DataUnavailable("red caída"), 0], [1] * 4)
    rep, _ = run(None, c, samples=4, poll=60.0, sources=src)
    f = fis(rep)["summary"]
    assert f["unobserved_gaps"] == 1 and f["source_stale_gaps"] == 0 and f["unobserved_gap_spans_s"] == [180.0]


def test_source_stale_span_over_limit_sets_exceeds_flags():
    c = Clock()
    rep, _ = run(None, c, samples=7, poll=60.0, sources=FakeSources(c, [0, S, S, S, S, S, 0], [1] * 7))
    f = fis(rep)
    assert f["summary"]["source_stale_gap_max_s"] == 360.0
    cmp_ = f["comparison_to_current_limit"]
    assert cmp_["source_stale_gap_exceeds_limit"] is True and cmp_["source_exceeds_limit"] is True
    assert cmp_["max_interval_exceeds_limit"] is None  # sin intervalos observados
    assert f["summary"]["stale_fraction"] == 0.0  # 0 por construcción en esta ruta


@pytest.mark.parametrize("url", [
    "https://data-api.binance.vision/api/v3/exchangeInfo?symbol=BTCUSDT",
    "https://data-api.binance.vision/api/v3/order",
    "https://data-api.binance.vision/api/v3/account",
    "https://evil.example.com/api/v3/time",
    "http://data-api.binance.vision/api/v3/time",
    "ftp://data-api.binance.vision/api/v3/time",
    "https://data-api.binance.vision:8443/api/v3/time",
    "/api/v3/time",
])
def test_guard_rejects_disallowed_requests_without_sending_or_counting(url):
    sent = []
    guard = F.GuardedTransport(lambda u: sent.append(u) or {}, 5)
    with pytest.raises(F.DisallowedRequest):
        guard(url)
    assert sent == [] and guard.requests == 0 and not guard.cap_hit
    guard("https://data-api.binance.vision/api/v3/time")  # lo permitido sigue funcionando
    assert guard.requests == 1


def test_guard_allowlist_checked_before_cap():
    guard = F.GuardedTransport(lambda u: {}, 1)
    guard("https://data-api.binance.vision/api/v3/trades?symbol=USDTMXN&limit=1")
    with pytest.raises(F.DisallowedRequest):
        guard("https://data-api.binance.vision/api/v3/order")
    assert not guard.cap_hit


def test_stats_nearest_rank():
    assert F.interval_stats([])["p95_s"] is None
    st = F.interval_stats([60.0] * 18 + [120.0, 600.0])
    assert st["count"] == 20 and st["p95_s"] == 120.0 and st["max_s"] == 600.0 and st["median_s"] == 60.0


@pytest.mark.parametrize("kw", [dict(samples=0), dict(samples=F.HARD_MAX_SAMPLES + 1), dict(duration_s=0),
                                dict(duration_s=float("nan")), dict(duration_s=F.HARD_MAX_DURATION_S + 1),
                                dict(poll_s=9.9), dict(poll_s=60.1), dict(poll_s=float("inf"))])
def test_config_validation(kw):
    with pytest.raises(ValueError):
        F.validate_config(**(dict(samples=1, duration_s=60.0, poll_s=10.0) | kw))
    with pytest.raises(ValueError):
        F.GuardedTransport(lambda u: None, 0)
    with pytest.raises(ValueError):
        F.GuardedTransport(lambda u: None, F.HARD_MAX_REQUESTS + 1)


def test_tool_does_not_change_thresholds():
    before = (market.MAX_AGE, RiskConfig().fx_max_age)
    c = Clock()
    run(Exchange(c), c, samples=1)
    assert before == (market.MAX_AGE, RiskConfig().fx_max_age) == (timedelta(minutes=5), timedelta(minutes=5))


def test_write_report_only_inside_out_dir_and_no_overwrite(tmp_path):
    c = Clock()
    rep, _ = run(Exchange(c), c, samples=1)
    out = tmp_path / "out"
    p = F.write_report(rep, out)
    assert p.parent == out and sorted(x.name for x in tmp_path.rglob("*") if x.is_file()) == [p.name]
    assert json.loads(p.read_text())["schema"] == F.REPORT_SCHEMA
    with pytest.raises(FileExistsError):
        F.write_report(rep, out)


# ---- CLI ----
def test_cli_refuses_without_allow_network(tmp_path, capsys):
    def never(url):
        raise AssertionError("no debe haber red")

    assert CLI.main(["--out-dir", str(tmp_path / "o")], inner_transport=never) == 2
    assert "RECHAZADO" in capsys.readouterr().err and not (tmp_path / "o").exists()


@pytest.mark.parametrize("extra", [["--poll-s", "1"], ["--poll-s", "61"], ["--duration-s", "86401"],
                                   ["--samples", "1001"], ["--max-requests", "2001"]])
def test_cli_rejects_unsafe_config(tmp_path, extra):
    assert CLI.main(["--allow-network", "--out-dir", str(tmp_path), *extra], inner_transport=lambda u: None) == 2


def test_cli_validates_out_dir_before_measuring(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    calls = []
    assert CLI.main(["--allow-network", "--out-dir", str(blocker / "sub")],
                    inner_transport=lambda u: calls.append(u)) == 2
    assert calls == []


def test_cli_with_injected_transport_writes_report(tmp_path):
    c = Clock()
    code = CLI.main(["--allow-network", "--out-dir", str(tmp_path / "o"), "--samples", "2", "--poll-s", "10"],
                    inner_transport=Exchange(c), clock=c, sleep=c.sleep)
    assert code == 0 and len(list((tmp_path / "o").glob("fx_frequency_*.json"))) == 1


@pytest.mark.parametrize("code", [429, 403])
def test_cli_exit_1_on_stop_codes(tmp_path, code):
    c = Clock()

    def limited(url):
        raise urllib.error.HTTPError(url, code, "x", {}, None)

    assert CLI.main(["--allow-network", "--out-dir", str(tmp_path), "--samples", "3"],
                    inner_transport=limited, clock=c, sleep=c.sleep) == 1
    assert len(list(tmp_path.glob("fx_frequency_*.json"))) == 1


def test_cli_exit_1_when_no_valid_sample(tmp_path):
    c = Clock()
    assert CLI.main(["--allow-network", "--out-dir", str(tmp_path), "--samples", "2"],
                    inner_transport=Exchange(c, trades=lambda o: 0), clock=c, sleep=c.sleep) == 1
    assert len(list(tmp_path.glob("fx_frequency_*.json"))) == 1


def test_cli_ctrl_c_writes_partial_report(tmp_path):
    c = Clock()
    ex = Exchange(c)
    n = []

    def interrupting(url):
        n.append(url)
        if len(n) == 6:
            raise KeyboardInterrupt
        return ex(url)

    assert CLI.main(["--allow-network", "--out-dir", str(tmp_path), "--samples", "5"],
                    inner_transport=interrupting, clock=c, sleep=c.sleep) == 1
    (f,) = tmp_path.glob("fx_frequency_*.json")
    assert json.loads(f.read_text())["run"]["stop_reason"] == "interrupted"


def test_cli_write_failure_exits_1_with_type_name_only(tmp_path, monkeypatch, capsys):
    c = Clock()

    def fail(report, out):
        raise OSError("/ruta/secreta")

    monkeypatch.setattr(CLI.F, "write_report", fail)
    assert CLI.main(["--allow-network", "--out-dir", str(tmp_path), "--samples", "1"],
                    inner_transport=Exchange(c), clock=c, sleep=c.sleep) == 1
    err = capsys.readouterr().err
    assert "OSError" in err and "secreta" not in err


def test_cli_unexpected_exception_without_partial_report_prints_type(tmp_path, capsys):
    calls = []

    def bad_clock():
        calls.append(1)
        raise RuntimeError("detalle interno")

    assert CLI.main(["--allow-network", "--out-dir", str(tmp_path)], inner_transport=lambda u: {},
                    clock=bad_clock, sleep=lambda s: None) == 1
    err = capsys.readouterr().err
    assert "RuntimeError" in err and "interno" not in err


def test_cli_unexpected_exception_with_partial_report_writes_it(tmp_path):
    c = Clock()

    def bad_sleep(s):
        raise RuntimeError("x")

    assert CLI.main(["--allow-network", "--out-dir", str(tmp_path), "--samples", "3"],
                    inner_transport=Exchange(c), clock=c, sleep=bad_sleep) == 1
    (f,) = tmp_path.glob("fx_frequency_*.json")
    assert json.loads(f.read_text())["run"]["stop_reason"] == "aborted:RuntimeError"


# ---- análisis estático: solo lectura pública ----
def test_static_scan_tool_is_public_read_only():
    files = [ROOT / "src/swingpilot/market_data/fx_frequency.py", ROOT / "scripts/fx_frequency.py"]
    forbidden_mods = ("swingpilot.security", "swingpilot.execution", "swingpilot.paper.exchange",
                      "swingpilot.telegram", "subprocess", "requests", "httpx", "socket", "ccxt", "binance")
    for path in files:
        text = path.read_text()
        for node in ast.walk(ast.parse(text)):
            names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                     else [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
            for n in names:
                assert not any(n == f or n.startswith(f + ".") for f in forbidden_mods), (path, n)
        low = text.lower()
        for token in ("api_key", "api_secret", "x-mbx-apikey", "listenkey", "/sapi", "/fapi", "/api/v3/order",
                      "/api/v3/account", "/api/v3/myTrades".lower(), "wss://", "https://", "\"post\"", "method=", "environ", "getenv"):
            assert token not in low, (path, token)
    assert F.ENDPOINTS == ("/api/v3/time", "/api/v3/klines", "/api/v3/trades")


# ---- corrida real: omitida por defecto ----
@pytest.mark.skipif(os.environ.get("SWINGPILOT_REAL_NETWORK_TESTS") != "1",
                    reason="red real solo con SWINGPILOT_REAL_NETWORK_TESTS=1 (DEC-055, tras QA)")
def test_real_network_smoke(tmp_path):
    assert CLI.main(["--allow-network", "--out-dir", str(tmp_path), "--samples", "2", "--poll-s", "10",
                     "--max-requests", "10"]) in (0, 1)
