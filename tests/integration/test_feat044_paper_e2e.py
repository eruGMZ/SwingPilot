"""FEAT-044 — lanzador E2E de Paper e inicialización de la cuenta (AC-044-1..4, 6, 7).
SINTÉTICO: transporte HTTP de mercado falso; Telegram es el servidor local del propio lanzador en 127.0.0.1.
Sin red externa (la fixture `local_only` impide toda conexión fuera de 127.0.0.1)."""
import importlib.util
import json
import os
import signal
import socket
import sys
import time
import urllib.parse
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from swingpilot.audit.event_store import RiskAuditStore  # noqa: E402
from swingpilot.engines import paper_cli as C  # noqa: E402
from swingpilot.paper import account as A  # noqa: E402
from swingpilot.paper.exchange import SimulatedExchange  # noqa: E402
from swingpilot.paper.market import Quote  # noqa: E402
from swingpilot.risk.account import DataUnavailable  # noqa: E402
from swingpilot.telegram import transport as T  # noqa: E402

_spec = importlib.util.spec_from_file_location("paper_e2e", ROOT / "scripts" / "paper_e2e.py")
E = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(E)


@pytest.fixture(autouse=True)
def local_only(monkeypatch):
    real = socket.socket.connect

    def connect(self, address):
        assert address[0] == "127.0.0.1", f"red externa: {address}"
        return real(self, address)

    monkeypatch.setattr(socket.socket, "connect", connect)


def market(url):
    u = urllib.parse.urlparse(url)
    q = dict(urllib.parse.parse_qsl(u.query))
    now = int(time.time() * 1000)
    if u.path == "/api/v3/time":
        return {"serverTime": now}
    if u.path == "/api/v3/trades":
        return [{"price": "20" if q["symbol"] == "USDTMXN" else "55000", "time": now - 100}]
    if u.path == "/api/v3/klines":
        return [[t, "55000", "55001", "54999", "55000", "1", t + 59_999, "1", 3]
                for t in range(int(q["startTime"]), int(q["endTime"]) + 1, 60_000)]
    return {"symbols": [{"symbol": "BTCUSDT", "filters": [
        {"filterType": "LOT_SIZE", "stepSize": "0.00001", "minQty": "0.00001"},
        {"filterType": "NOTIONAL", "minNotional": "5"}]}]}


def launch(tmp, *, on_iteration=None, duration="1.5", extra=()):
    argv = ["--allow-network", "--data-dir", str(tmp / "data"), "--out-dir", str(tmp / "out"),
            "--duration", duration, "--interval", "0.05", *extra]
    before = set((tmp / "out").glob("paper_e2e_*.json"))
    code = E.main(argv, inner_transport=market, on_iteration=on_iteration)
    new = set((tmp / "out").glob("paper_e2e_*.json")) - before
    return code, json.loads(new.pop().read_text()) if new else None


def command(tmp, text):
    with (tmp / "out" / "telegram_commands.txt").open("a") as fh:
        fh.write(text + "\n")


def test_ac_044_1_refuses_without_network_permission_or_local_telegram(tmp_path):
    base = ["--data-dir", str(tmp_path / "data"), "--out-dir", str(tmp_path / "out"), "--duration", "60"]
    assert E.main(base, inner_transport=market) == 2
    assert E.main(["--allow-network", "--telegram-host", "api.telegram.org", *base], inner_transport=market) == 2
    long_run = ["--allow-network", *base[:-1], "10830"]                 # una vuelta más que 3 h a 30 s
    assert E.main(long_run, inner_transport=market) == 2
    assert list(tmp_path.iterdir()) == []
    for url in ("https://api.telegram.org", "http://localhost:80", "http://127.0.0.1.evil.example:80",
                "http://x@127.0.0.1:80", "http://127.0.0.1:80/x", "https://127.0.0.1:80"):
        with pytest.raises(ValueError):
            E.check_local_url(url)
    assert E.check_local_url("http://127.0.0.1:8123")


def test_ac_044_1_guard_keeps_read_only_allowlist_with_its_own_cap():
    guard = E.RunGuard(lambda url: {}, 3)
    with pytest.raises(Exception):
        guard("https://api.binance.com/api/v3/order")
    for _ in range(3):
        guard("https://data-api.binance.vision/api/v3/time")
    with pytest.raises(Exception):
        guard("https://data-api.binance.vision/api/v3/time")
    assert guard.requests == 3 and guard.cap_hit
    assert E.request_cap(10800, 30) == E.MAX_GETS == 4520 and E.HARD_MAX_REQUESTS == 2000
    assert E.RunGuard(lambda url: {}, E.MAX_GETS).max_requests == 4520
    for bad in (0, E.MAX_GETS + 1, 10.0):
        with pytest.raises(ValueError):
            E.RunGuard(lambda url: {}, bad)


def test_ac_044_2_3_4_run_report_restart_and_confirmation(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.invalid:3128")        # neutralizado y restaurado
    base = T.API_BASE
    code, first = launch(tmp_path)
    assert code == 0 and first["finished"] and first["classification"] == "SINTÉTICO"
    assert first["outcome"] == "stopped:duration" and first["launch"] == 1
    assert first["iterations"] > 0 and first["heartbeats"]["count"] > first["iterations"]
    assert first["closed_candles"]["count"] >= 1 and first["requests"]["gets"] > 0
    assert first["items"]["mercado"].startswith("SINTÉTICO")
    assert first["safe_mode_released_utc"] is None and set(first["heartbeats"]["by_state"]) <= {"SAFE_MODE", "STOPPED"}
    assert first["startups"][0]["safe_mode"] and first["startups"][0]["reconciliation_failures"] == []
    assert T.API_BASE == base and os.environ["HTTP_PROXY"] == "http://proxy.invalid:3128"

    command(tmp_path, "/confirm_startup")                    # escrita con el proceso parado: no cuenta
    state = json.loads((tmp_path / "data" / "e2e_state.json").read_text())
    code, second = launch(tmp_path)
    assert second["launch"] == 2 and second["restarts"] == {"relaunches": 1, "internal": 0}
    assert second["startups"][0]["safe_mode"] and second["safe_mode_released_utc"] is None

    sent = []

    def confirm(run):
        if not sent and run.report["iterations"] >= 1:
            sent.append(command(tmp_path, "/confirm_startup"))

    code, third = launch(tmp_path, on_iteration=confirm)
    assert code == 0 and third["safe_mode_released_utc"] is not None and "RUNNING" in third["heartbeats"]["by_state"]
    after = json.loads((tmp_path / "data" / "e2e_state.json").read_text())
    assert after["next_update_id"] > state["next_update_id"]
    assert int((tmp_path / "data" / "telegram_offset").read_text()) == after["next_update_id"]

    audit = RiskAuditStore(tmp_path / "data" / "audit.db")           # una sola inicialización en 3 lanzamientos
    assert len(audit.by_correlation(A.INIT_CORRELATION_ID)) == 1
    audit.close()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["data", "out"]
    text = caplog.text + "".join(p.read_text() for p in (tmp_path / "out").iterdir())
    assert E.FAKE_TOKEN not in text and "Hecho: salir del modo seguro." in text


def test_ac_044_4_sigterm_stops_cleanly_with_report(tmp_path):
    previous = signal.getsignal(signal.SIGTERM)
    code, report = launch(tmp_path, duration="10",
                          on_iteration=lambda run: run.report["iterations"] == 2 and os.kill(os.getpid(), signal.SIGTERM))
    assert code == 0 and report["finished"] and report["outcome"] == "stopped:SIGTERM"
    assert report["requests"]["gets"] <= E.GETS_PER_ITERATION * report["iterations"] + E.GETS_FIXED
    print("GET por vuelta:", report["requests"]["gets"], report["iterations"], report["errors"])
    assert signal.getsignal(signal.SIGTERM) is previous


def test_ac_044_5_injects_once_after_confirmation_and_reaches_execution(tmp_path):
    code, report = launch(tmp_path, extra=["--inject-proposal"])          # sin /confirm_startup
    assert code == 0 and report["proposal"] is None and report["items"]["propuesta"] == "NO INYECTADA"

    sent = []

    def confirm(run):
        if not sent and run.report["iterations"] >= 1:
            sent.append(command(tmp_path, "/confirm_startup"))

    code, report = launch(tmp_path, on_iteration=confirm, duration="4", extra=["--inject-proposal"])
    done = report["proposal"]
    print(done, report["errors"])
    assert code == 0 and done["approval"].startswith("SIMULADA") and done["classification"] == "SINTÉTICO"
    assert done["state"] == "POSITION_OPEN" and "AWAITING_AUTH" in done["states_seen"]
    print("GET/vuelta con posición:", report["requests"]["gets"], report["iterations"])
    assert report["requests"]["gets"] <= E.GETS_PER_ITERATION * report["iterations"] + E.GETS_FIXED
    p = done["proposal"]
    assert p["strategy_id"] == "SINTETICO-G5-P3" and p["strategy_version"] == "0.0.0-sintetico"
    assert (p["entry_price_target"], p["stop_loss_price"], p["take_profit_price"]) == (55000.0, 53900.0, 57200.0)
    assert p["entry_zone"] == {"min": 54725.0, "max": 55275.0}
    assert "SINTÉTICO: evaluación de prueba" in (tmp_path / "out" / "telegram_log.jsonl").read_text()

    sent.clear()
    code, again = launch(tmp_path, on_iteration=confirm, extra=["--inject-proposal"])
    assert again["safe_mode_released_utc"] and again["proposal"]["operation_id"] == done["operation_id"]
    assert again["proposal"]["injected_utc"] == done["injected_utc"]
    log = (tmp_path / "out" / "telegram_log.jsonl").read_text()
    assert log.count("SOLICITUD DE AUTORIZACI") == 1


def test_ac_044_5_stub_client_is_explicit_and_never_a_real_one():
    client = E.SyntheticRiskAnalyst()
    assert client and E.AIProviderAdapter(client=client)._client is client


def _stub_run(tmp_path):
    """Run con runtime, Telegram y precio falsos: solo la decisión de inyectar."""
    processed, ops = [], {}
    telegram = SimpleNamespace(state={}, push_button=lambda *a: None)
    telegram.save_state = lambda key, value: telegram.state.__setitem__(key, value)
    sources = SimpleNamespace(price_btc_usdt=lambda: Quote(Decimal("55000"), datetime.now(timezone.utc)),
                              closed_candles=lambda since: [])
    run = E.Run(tmp_path / "r.json", E.RunGuard(market, 1), sources, telegram, real_market=False,
                params={}, inject=True)
    store = SimpleNamespace(in_states=lambda states: list(ops), get=ops.get)
    run.runtime = SimpleNamespace(
        states=SimpleNamespace(safe_mode=False), recovery=SimpleNamespace(blocking_cause=None), degraded=False,
        service=SimpleNamespace(store=store),
        production=SimpleNamespace(process_proposal=lambda m: processed.append(m) or
                                   {"operation_id": "op", "state": "RISK_REJECTED"}))
    return run, processed, ops


def test_ac_044_5_nothing_injected_while_blocked_degraded_or_in_safe_mode(tmp_path):
    run, processed, _ = _stub_run(tmp_path)
    rt = run.runtime
    for target, name, value in ((rt.recovery, "blocking_cause", "EXCHANGE_DESYNC"), (rt, "degraded", True),
                                (rt.states, "safe_mode", True)):
        previous = getattr(target, name)
        setattr(target, name, value)
        run._maybe_inject()
        assert processed == [] and run.telegram.state == {}, name
        setattr(target, name, previous)
    run._maybe_inject()
    assert len(processed) == 1


def test_ac_044_5_stored_test_operation_blocks_injection_without_marker(tmp_path):
    run, processed, ops = _stub_run(tmp_path)
    ops["old"] = {"record": {"proposal": {"strategy_id": E.STRATEGY_ID}}}
    run._maybe_inject()
    assert processed == [] and run.telegram.state == {}
    assert run.report["items"]["propuesta"].startswith("NO INYECTADA: el directorio")


def test_internal_restart_clears_the_safe_mode_release(tmp_path):
    seen = {"confirmed": False, "crashed": False, "released_after_crash": []}

    def hook(run):
        if not seen["confirmed"] and run.report["iterations"] >= 1:
            seen["confirmed"] = True
            command(tmp_path, "/confirm_startup")
        elif not seen["crashed"] and run.report["safe_mode_released_utc"]:
            seen["crashed"] = True
            raise RuntimeError("caída simulada")
        elif seen["crashed"]:
            seen["released_after_crash"].append(run.report["safe_mode_released_utc"])

    code, report = launch(tmp_path, on_iteration=hook, duration="8")         # supervise espera 5 s
    assert code == 0 and seen["crashed"] and report["restarts"]["internal"] == 1
    assert len(report["startups"]) == 2 and report["startups"][1]["safe_mode"]
    assert seen["released_after_crash"] and set(seen["released_after_crash"]) == {None}
    assert report["safe_mode_released_utc"] is None


class Sources:
    def __init__(self, fail=False):
        self.fail = fail

    def fx_usdt_mxn(self):
        if self.fail:
            raise DataUnavailable("sin FX")
        return Quote(Decimal("20"), datetime.now(timezone.utc))

    def fx_usdt_mxn_at(self, when):
        return self.fx_usdt_mxn()


def paper_run(tmp, sources):
    envf = tmp / ".env"
    envf.write_text("X=1\n")
    seen = {}

    def supervisor(factory, stop, **kw):
        runtime = factory()
        try:
            seen["balances"] = runtime.exchange.balances()
        finally:
            runtime.close()

    class Transport:
        def send_message(self, *a, **k):
            return "1"

        def disable_buttons(self, *a):
            pass

    code = C.main(["paper", "run", "--data-dir", str(tmp), "--owner-id", "42", "--chat-id", "42",
                   "--env-file", str(envf)], supervisor=supervisor, sources_builder=lambda: sources,
                  transport_builder=lambda p, o: Transport())
    return code, seen


def test_ac_044_7_paper_run_initializes_once_and_never_resets(tmp_path):
    code, seen = paper_run(tmp_path, Sources())
    assert code == 0 and str(seen["balances"].usdt_free) == "150.00000000"
    exchange = SimulatedExchange(tmp_path / "paper_exchange.db", market=Sources(), run_mode="PAPER")
    exchange._db.execute("UPDATE account SET usdt_free='7'")            # cuenta ya usada
    exchange.close()
    code, seen = paper_run(tmp_path, Sources(fail=True))                # existente: ni FX ni reinicio
    assert code == 0 and str(seen["balances"].usdt_free) == "7"
    (tmp_path / "paper_exchange.db").unlink()                           # perdida pero auditada: no se recrea
    code, seen = paper_run(tmp_path, Sources())
    assert code == C.EXIT_CONFIG and seen == {}


def test_ac_044_7_missing_data_fails_closed_and_releases_lock(tmp_path):
    code, seen = paper_run(tmp_path, Sources(fail=True))
    assert code == C.EXIT_CONFIG and seen == {}
    assert paper_run(tmp_path, Sources())[0] == 0                       # candado liberado
