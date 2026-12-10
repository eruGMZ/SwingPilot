"""FEAT-036 PARTE A — proceso Paper continuo (AC-036-1, AC-036-5; obligaciones de cableado).
SINTÉTICO: fuentes de mercado, transporte de Telegram y reloj falsos; exchange simulado; sin red."""
import ast
import json
import socket
import sys
import threading
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from swingpilot.audit import EventStore  # noqa: E402
from swingpilot.audit.event_store import RiskAuditStore  # noqa: E402
from swingpilot.execution.lock import ProcessLockHeld  # noqa: E402
from swingpilot.engines import paper_runner as R  # noqa: E402
from swingpilot.paper.market import Filters, Quote  # noqa: E402

OWNER = "owner-36"
NOW = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)


class Sources:
    """MarketPort + velas + tipo de cambio falsos."""
    def price_btc_usdt(self): return Quote(D("55000"), NOW)
    def fx_usdt_mxn(self): return Quote(D("20"), NOW)
    def fx_usdt_mxn_at(self, when): return Quote(D("20"), NOW)
    def instrument_filters(self): return Filters(D("0.00001"), D("0.00001"), D("5"), NOW)
    def closed_candles(self, since): return []


class Transport:
    def __init__(self): self.sent = []; self.updates = []
    def get_updates(self):
        out, self.updates = self.updates, []
        return out
    def send_message(self, chat, text, buttons=None):
        self.sent.append(text); return str(len(self.sent))
    def disable_buttons(self, chat, ref): pass


def make(tmp, **kw):
    return R.build_paper_runtime(
        data_dir=tmp / "data", owner_id=OWNER, chat_id="c1", clock=lambda: NOW, sources=Sources(),
        transport=kw.pop("transport", None) or Transport(), audit_store=RiskAuditStore(tmp / "audit.db"),
        message_store=EventStore(tmp / "messages.db"), orchestrator=None, **kw)


@pytest.fixture
def rt(tmp_path):
    r = make(tmp_path)
    yield r
    r.close()


def test_exchange_built_with_run_mode_paper(tmp_path, monkeypatch):
    seen = {}
    real = R.SimulatedExchange
    monkeypatch.setattr(R, "SimulatedExchange", lambda *a, **k: seen.update(k) or real(*a, **k))
    make(tmp_path).close()
    assert seen["run_mode"] == "PAPER" and "test_fill_policy" not in seen


def test_single_lock_shared_and_second_process_refused(tmp_path, rt):
    assert rt.entry._lock is rt.lock and rt.entry._owns_lock is False
    with pytest.raises(ProcessLockHeld):
        make(tmp_path)                                 # segundo mutador: ni siquiera abre los almacenes
    rt.close()
    make(tmp_path).close()                             # liberado: se puede volver a tomar


def test_wiring_obligations(rt):
    assert rt.service.run_mode == "PAPER" and rt.service.risk_states is rt.states
    assert rt.production._svc is rt.service and rt.production._states is rt.states
    assert rt.entry._on_filled == rt.protection.on_entry_filled
    assert rt.entry._on_equity == rt.exits.update_equity
    assert rt.bot._exit_engine is rt.exits and rt.exits._protection is rt.protection
    assert rt.states._cancel_pending_entries == rt.entry.cancel_pending_entries


def test_start_keeps_safe_mode_and_heartbeat_has_state_only(rt, tmp_path):
    rep = rt.start()
    assert any("exchange no consultable" in f for f in rep["failures"])      # sin capital inicial: Fail-Closed
    assert "EXCHANGE_DESYNC" in rt.states.states() and rt.states.safe_mode
    rt.exchange.initialize(D("150"), {"source": "test"})
    assert rt.recovery.reconcile("PERIODIC") is True                         # conciliado; el modo seguro sigue
    assert rt.states.safe_mode            # nunca se confirma solo
    rt.run_once()
    assert rt.states.safe_mode
    beat = json.loads((tmp_path / "data" / "heartbeat.json").read_text())
    assert set(beat) == {"timestamp_utc", "state", "iteration"} and beat["state"] == "SAFE_MODE"
    assert beat["iteration"] == 1
    rt.states.confirm_startup(OWNER)                                # el propietario sí puede
    assert not rt.states.safe_mode


def test_cycle_order_and_failure_degrades_without_stopping(rt, tmp_path):
    rt.start()
    calls = []
    rt.recovery.reconcile = lambda phase="PERIODIC": calls.append(phase) or True
    rt.production.tick = lambda: calls.append("tick")
    rt.recovery.tick = lambda: calls.append("recovery.tick")
    rt.run_once()
    assert calls == ["BEFORE_CYCLE", "tick", "AFTER_CYCLE", "recovery.tick"]
    rt.production.tick = lambda: (_ for _ in ()).throw(RuntimeError("fallo"))
    rt.run_once()
    assert rt.degraded
    assert calls.count("AFTER_CYCLE") == 2 and calls[-1] == "recovery.tick"       # el bucle siguió
    assert json.loads((tmp_path / "data" / "heartbeat.json").read_text())["state"] == "DEGRADED"
    assert rt.iteration == 2


def test_writers_only_on_lock_thread(rt):
    rt.start()
    errors = []
    t = threading.Thread(target=lambda: _try(rt.run_once, errors))
    t.start(); t.join()
    assert errors and isinstance(errors[0], RuntimeError)


def _try(fn, errors):
    try:
        fn()
    except Exception as exc:
        errors.append(exc)


def test_supervise_restarts_and_releases_lock(tmp_path):
    attempts = []

    def factory():
        attempts.append(1)
        r = make(tmp_path)
        if len(attempts) == 1:
            r.start = lambda: (_ for _ in ()).throw(RuntimeError("caída"))
        return r

    stop = threading.Event()
    restarts = R.supervise(factory, stop, interval=0, backoff=0, sleep=lambda s: None, max_iterations=2)
    assert restarts == 1 and len(attempts) == 2
    make(tmp_path).close()                                       # el candado quedó libre


def test_supervise_gives_up_and_does_not_retry_lock_held(tmp_path):
    with pytest.raises(RuntimeError):
        R.supervise(lambda: (_ for _ in ()).throw(RuntimeError("x")), threading.Event(),
                    max_restarts=1, backoff=0, sleep=lambda s: None)
    holder = make(tmp_path)
    with pytest.raises(ProcessLockHeld):
        R.supervise(lambda: make(tmp_path), threading.Event(), sleep=lambda s: None)
    holder.close()


# ---------------------------------------------------------------- AC-036-5
def test_ac_036_5_process_guard_blocks_private_binance(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [("ok",)])
    with R.public_only_guard():
        assert socket.getaddrinfo("data-api.binance.vision", 443) == [("ok",)]
        for host in ("api.binance.com", "fapi.binance.com", "testnet.binance.vision"):
            with pytest.raises(PermissionError):
                socket.getaddrinfo(host, 443)
        assert socket.getaddrinfo("localhost", 80) == [("ok",)]
    assert socket.getaddrinfo("api.binance.com", 443) == [("ok",)]      # restaurado al salir


def test_ac_036_5_paper_sources_have_no_private_access():
    banned = ("api_key", "apikey", "api_secret", "x-mbx", "signature", "hmac", "/api/v3/account",
              "/api/v3/order", "/sapi", "urlopen", "vault", "credential")
    for path in (ROOT / "src/swingpilot/engines/paper_runner.py", ROOT / "src/swingpilot/execution/lock.py"):
        text = path.read_text().lower()
        for token in banned:
            assert token not in text, (path.name, token)
        for node in ast.walk(ast.parse(text)):
            names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                     else [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
            assert not any(n.split(".")[0] in ("requests", "httpx", "urllib", "binance", "aiohttp") for n in names)


def test_ac_036_5_paper_and_execution_packages_stay_network_free():
    """El guard estático de test_paper_exchange cubre paper/ y execution/ (incluido lock.py); aquí se
    comprueba además que ninguno nombra un endpoint privado, y (AST) que el runner solo toca `socket` dentro de public_only_guard."""
    for pkg in ("paper", "execution"):
        for path in (ROOT / "src/swingpilot" / pkg).glob("*.py"):
            text = path.read_text().lower()
            assert "api.binance.com" not in text and "/api/v3/account" not in text, path.name
    tree = ast.parse((ROOT / "src/swingpilot/engines/paper_runner.py").read_text())
    guard = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "public_only_guard")
    inside = {id(n) for n in ast.walk(guard)}
    uses = [n for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id == "socket"]
    assert uses and all(id(n) in inside for n in uses)


def _msg(sender, text):
    return {"message": {"from": {"id": sender}, "chat": {"id": sender}, "text": text, "date": int(NOW.timestamp())}}


def test_update_intake_owner_confirm_startup_releases_safe_mode(tmp_path):
    tr = Transport()
    r = make(tmp_path, transport=tr)
    try:
        r.start()
        r.exchange.initialize(D("150"), {"source": "test"})
        r.run_once()                                   # sin actualizaciones: no-op
        assert r.states.safe_mode
        tr.updates.append(_msg("999", "/confirm_startup"))
        r.run_once()
        assert r.states.safe_mode                      # no propietario: sin efecto
        tr.updates.append(_msg(OWNER, "/confirm_startup"))
        r.run_once()
        assert not r.states.safe_mode                  # por la ruta real del bot
    finally:
        r.close()


def test_no_update_source_means_no_intake(tmp_path):
    class Bare:
        def send_message(self, chat, text, buttons=None): return "1"
        def disable_buttons(self, chat, ref): pass
    r = make(tmp_path, transport=Bare())
    try:
        assert r.update_source is None
        r.start(); r.run_once()
    finally:
        r.close()


def test_gate_rejection_is_per_operation_and_reported_once(rt):
    from swingpilot.operations import GateRejected
    rt.start()
    rt.recovery.reconcile = lambda phase="PERIODIC": True   # OBS-1: la prueba aísla el rechazo de la puerta, no la reconciliación
    sent = []
    real_in = rt.service.store.in_states
    rt.service.store.in_states = lambda states, *a, **k: ["bad", "good"] if tuple(states) == ("AUTHORIZED",) else real_in(states, *a, **k)
    rt.entry.execute_entry = lambda op: (_ for _ in ()).throw(GateRejected("x", "STATE")) if op == "bad" else sent.append(op)
    notes = []
    rt.bot.notify_owner = lambda t: notes.append(t) or True
    for _ in range(3):
        rt.run_once()
        assert not rt.degraded
    assert sent == ["good"] * 3
    assert len([n for n in notes if "bad" in n]) == 1


def test_obs1_pending_blocking_cause_stops_authorized_entry_even_after_confirm_startup(tmp_path):
    """FEAT-037 OBS-1: causa de bloqueo de recuperación pendiente + /confirm_startup + operación AUTHORIZED →
    execute_entry NO se llama (ni por run_once ni llamando directamente a la ruta de envío)."""
    tr = Transport()
    r = make(tmp_path, transport=tr)
    try:
        r.start()
        def boom(reason): raise RuntimeError("almacén de estado caído")
        r.states.activate_exchange_desync = boom
        r.recovery._blocking_cause = r.recovery._pending_reason = "arranque pendiente"
        tr.updates.append(_msg(OWNER, "/confirm_startup"))
        sent = []
        real_in = r.service.store.in_states
        r.service.store.in_states = lambda st, *a, **k: ["op"] if tuple(st) == ("AUTHORIZED",) else real_in(st, *a, **k)
        r.entry.execute_entry = lambda op: sent.append(op)
        r.run_once()
        assert not r.states.safe_mode and r.recovery.blocking_cause is not None
        r._execute_authorized()                          # defensa en profundidad: la propia puerta del runner
        assert sent == []
    finally:
        r.close()


def test_supervise_runs_under_public_only_guard(tmp_path, monkeypatch):
    hosts = []
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **k: hosts.append(host) or [("ok",)])
    inner = {}

    def factory():
        r = make(tmp_path)
        real_once = r.run_once

        def once():
            for h in ("data-api.binance.vision", "api.binance.com"):
                try:
                    socket.getaddrinfo(h, 443)
                except PermissionError:
                    inner[h] = "blocked"
            real_once()
        r.run_once = once
        return r

    R.supervise(factory, threading.Event(), interval=0, sleep=lambda s: None, max_iterations=1)
    assert inner == {"api.binance.com": "blocked"}
    assert all(h == "data-api.binance.vision" for h in hosts if "binance" in str(h))


def test_close_closes_bot_outbox(tmp_path):
    import sqlite3
    r = make(tmp_path)
    r.close()
    with pytest.raises(sqlite3.ProgrammingError):
        r.bot._db.execute("select 1")


# ---------------------------------------------------------------- AC-036-4 / AC-036-2 (SINTÉTICO)
sys.path.insert(0, str(ROOT / "tests" / "integration"))
sys.path.insert(0, str(ROOT / "tests" / "unit"))


class _FixtureStrategy:
    is_fixture = True
    strategy_id, version, family, status = "S1", "1.0.0", "TREND_FOLLOWING", "APPROVED"
    experiment_ref, signal_timeframe, required_regimes = "EXP-1", "H4", None


@pytest.mark.parametrize("mode", ["RESEARCH", "PAPER", "LIVE"])
def test_ac_036_4_fixture_strategy_not_selectable_in_any_mode(mode):
    from swingpilot.engines.strategy import FixtureStrategyForbidden, select_strategies
    with pytest.raises(FixtureStrategyForbidden):
        select_strategies(mode, [_FixtureStrategy()])
    assert select_strategies(mode, []) == []
    with pytest.raises(ValueError):
        select_strategies("BOGUS", [])


def test_ac_036_4_runtime_refuses_fixture_strategy_cycle(tmp_path):
    from types import SimpleNamespace
    from swingpilot.engines.strategy import FixtureStrategyForbidden
    cycle = SimpleNamespace(strategy=SimpleNamespace(strategies=[_FixtureStrategy()]))
    with pytest.raises(FixtureStrategyForbidden):
        make(tmp_path, decision_cycle=cycle)
    make(tmp_path).close()                                  # nada quedó tomado: el candado está libre


def _market():
    from swingpilot.engines.common import MarketInput
    from swingpilot.market_data.candles import Candle, interval_ms
    DAY, H = 86_400_000, 3_600_000
    server = 1_700_000_000_000 // DAY * DAY + 300 * DAY + 5 * H + 7

    def series(interval, n):
        iv = interval_ms(interval)
        first = (server // iv) * iv - iv - (n - 1) * iv
        return [Candle(interval, first + k * iv, first + k * iv + iv - 1, 55000.0 + k % 20, 55100.0 + k % 20,
                       54900.0 + k % 20, 55050.0 + k % 20, 5.0) for k in range(n)]
    return MarketInput({"D1": series("1d", 60), "H4": series("4h", 60), "H1": series("1h", 60)},
                       source="snapshot", server_time_ms=server, snapshot_id="SNAP-FEAT036")


class _EntryStrategy(_FixtureStrategy):
    def evaluate_entry(self, mk, regime, ml):
        from swingpilot.engines.strategy import EntryEvaluation, EntryProposal
        return EntryEvaluation(EntryProposal(
            conditions=[{"condition_id": "c1", "description": "t", "timeframe": "H4", "observed_value": 1.0,
                         "threshold": 0.5, "operator": ">", "satisfied": True}],
            entry_zone={"min": 54500.0, "max": 55500.0}, entry_reference_price=55000.0,
            stop_loss={"price": 54000.0, "method": "TEST", "parameters": {}},
            exit_mechanism={"type": "STOP_LOSS", "trigger_condition": "precio ≤ stop",
                            "execution_method": "stop en Binance", "failure_procedure": "cierre protector"},
            invalidation_conditions=["cierre bajo la zona"]))

    def evaluate_exit(self, mk, pos): return None
    def trailing_stop(self, mk, pos): return None


class _Clock:
    def __init__(self): self.now = NOW
    def __call__(self): return self.now


def _full(tmp, strategies, regime=None):
    """Runtime Paper real + DecisionCycle E1..E9 (LLM falso). La estrategia de fixtures NO pasa por
    build_paper_runtime (la guarda la rechaza): se inyecta en la prueba, que es SINTÉTICA."""
    from swingpilot.ai import AIOrchestrator
    from swingpilot.ai.provider import AIProviderAdapter
    from swingpilot.engines.cycle import DecisionCycle
    from swingpilot.engines.ml import MLEngine
    from swingpilot.engines.regime import RegimeEngine
    from swingpilot.engines.strategy import StrategyEngine
    from swingpilot.ml.registry import ModelRegistry
    from swingpilot.telegram.bot import analysis_from_store
    from test_feat028_cycle import RISK_ANALYST_BODY, RoutingClient
    from test_orchestrator import RoutingClient as SynthClient, synthesis

    messages = EventStore(tmp / "messages.db")

    def synth(inp):
        ids = [v["analysis_id"] for v in inp["context"]["inputs"].values()]
        c = inp["context"]["phase2"]["strategy_candidate"][0]
        return synthesis(ids, "TRADE_PROPOSAL", {
            "asset": "BTC/USDT", "direction": "LONG", "entry_zone": c["entry_zone"],
            "stop_loss": c["stop_loss"]["price"], "take_profit": None, "strategy_id": c["strategy_id"],
            "strategy_version": c["strategy_version"], "rationale": "señal H4", "conflicting_signals": [],
            "uncertainty_notes": "ninguna"})

    class _NoExp:
        def eligible_state(self, eid): return None

    ra_orch = AIOrchestrator(AIProviderAdapter(RoutingClient(risk_analyst=RISK_ANALYST_BODY),
                                               sleep=lambda s: None), messages)
    tr = Transport()
    clock = _Clock()
    rt_audit = RiskAuditStore(tmp / "audit.db")
    rt = R.build_paper_runtime(
        data_dir=tmp / "data", owner_id=OWNER, chat_id=OWNER, clock=clock, sources=Sources(),
        transport=tr, audit_store=rt_audit, message_store=messages,
        orchestrator=ra_orch, analysis_lookup=analysis_from_store(messages))
    cyc_orch = AIOrchestrator(AIProviderAdapter(SynthClient(decision_synthesis=synth), sleep=lambda s: None), messages)
    rt.production._cycle = DecisionCycle(regime or RegimeEngine(), MLEngine(ModelRegistry(tmp / "ml.db", _NoExp())),
                                         StrategyEngine(list(strategies)), cyc_orch, messages,
                                         bars_per_timeframe=30, risk_states=rt.states)
    rt.cycle_input = _market
    rt.test_clock = clock
    from swingpilot.paper.account import initialize_paper_account
    initialize_paper_account(rt.exchange, Sources(), rt_audit, lambda: NOW)      # 3000 MXN / 20 = 150 USDT, auditado
    return rt, tr


def _owner_confirms(rt, tr):
    tr.updates.append(_msg(OWNER, "/confirm_startup"))
    rt.run_once()
    assert not rt.states.safe_mode


def test_ac_036_4_full_cycle_entry_protection_exit_through_runner(tmp_path):
    """E1..E9 (estrategia de fixtures, no seleccionable) → solicitud → /approve del propietario → entrada →
    stop (protección) → salida manual por Telegram → CLOSED, todo desde `run_once` del runner. El régimen
    se propaga al ciclo siguiente (AC-036-2). SINTÉTICO: LLM, estrategia, ET-10, Telegram y velas falsos;
    exchange y cuenta de Paper reales."""
    import datetime
    import unittest.mock as mock
    from swingpilot.engines.strategy import StrategyEngine
    rt, tr = _full(tmp_path, [_EntryStrategy()])
    cb = lambda data, ref: {"callback_query": {"from": {"id": OWNER}, "data": data,       # noqa: E731
                                               "message": {"message_id": ref, "chat": {"id": OWNER}}}}
    try:
        rt.start()
        assert rt.production.last_regime_state is None
        with mock.patch.object(StrategyEngine, "_et10", lambda self, approved: {
                (s.strategy_id, s.version): {"result": "ELIGIBLE", "nature": None, "causes": {}} for s in approved}):
            _owner_confirms(rt, tr)                          # el modo seguro solo lo levanta el propietario
            rt.run_once()
        assert rt.production.last_regime_state is not None   # régimen del ciclo guardado para el siguiente
        rt.cycle_input = None
        (op,) = rt.service.store.in_states(("AWAITING_AUTH",))
        ref = rt.service.store.get(op)["record"]["auth_request"]["authorization_reference"]
        tr.updates.append(cb(f"A:{op}", ref))                # aprobación humana por la ruta real del bot
        rt.run_once()
        assert rt.service.store.get(op)["state"] == "POSITION_OPEN"       # entrada simulada + stop colocado
        assert rt.exchange.balances().btc_locked > 0                      # el stop retiene el BTC
        tr.updates.append(_msg(OWNER, f"/exit {op}"))
        rt.run_once()
        tr.updates.append(cb(f"X:{op}", str(len(tr.sent))))
        for _ in range(3):
            rt.test_clock.now += datetime.timedelta(minutes=3)
            rt.run_once()
        assert rt.service.store.get(op)["state"] == "CLOSED" and not rt.degraded
        assert rt.exchange.balances().btc_locked == 0
    finally:
        rt.close()


def test_ac_036_4_operation_without_approved_strategy_yields_no_approved_strategy(tmp_path):
    from swingpilot.engines.strategy import select_strategies
    rt, tr = _full(tmp_path, select_strategies("PAPER", []))
    try:
        rt.start()
        _owner_confirms(rt, tr)
        rep = rt.production._cycle.run(_market(), mode="PAPER")
        assert rep.outcome != "PROPOSAL_EMITTED"
        assert "NO_APPROVED_STRATEGY" in json.dumps(rep.__dict__, default=str)
    finally:
        rt.close()


class _LowSpec:
    """Clasificador de prueba: siempre LOW, con persistencia de 2 velas (el régimen se confirma en el 2.º ciclo)."""
    classifier_id, version, timeframe = "test-low", "0.0.1", "D1"
    labels, min_bars, persistence_bars = ("LOW", "HIGH"), 20, 2

    def measure(self, bars): return {"m": 1.0}
    def classify(self, m, current): return "LOW"
    def margins(self, m): return {"m": 0.0}


class _LowStrategy(_EntryStrategy):
    required_regimes = ("LOW",)


def _spy_cycle(rt):
    """Envuelve DecisionCycle.run: registra (regime_state recibido, resultado) de cada ciclo; el real sigue ejecutándose."""
    cyc = rt.production._cycle
    real, log = cyc.run, []

    def run(market, **kw):
        rep = real(market, **kw)
        log.append({"received": kw.get("regime_state"), "returned": rep.regime_state, "outcome": rep.outcome})
        return rep
    cyc.run = run
    return log


def _run_decisions(rt, tr, n):
    """Confirma el arranque (propietario) y ejecuta `n` ciclos; ET-10 declarado ELIGIBLE (SINTÉTICO)."""
    import unittest.mock as mock
    from swingpilot.engines.strategy import StrategyEngine
    with mock.patch.object(StrategyEngine, "_et10", lambda self, approved: {
            (s.strategy_id, s.version): {"result": "ELIGIBLE", "nature": None, "causes": {}} for s in approved}):
        if rt.states.safe_mode:
            _owner_confirms(rt, tr)                       # este run_once ya ejecuta el ciclo 1
            n -= 1
        for _ in range(n):
            rt.run_once()


def test_ac_036_2_regime_state_of_cycle_n_is_exactly_the_input_of_cycle_n_plus_1(tmp_path):
    from swingpilot.engines.regime import RegimeEngine, RegimeState
    rt, tr = _full(tmp_path, [_LowStrategy()], regime=RegimeEngine(_LowSpec()))
    try:
        rt.start()
        log = _spy_cycle(rt)
        _run_decisions(rt, tr, 2)
        assert len(log) == 2
        assert log[0]["received"] is None                           # primer ciclo: el motor parte de RegimeState()
        assert log[0]["returned"] == RegimeState(label=None, bars_in_regime=0, candidate="LOW", candidate_count=1)
        assert log[1]["received"] == log[0]["returned"]             # exactamente el estado devuelto por el ciclo 1
        assert log[1]["returned"].label == "LOW"                    # confirmado en el 2.º ciclo
    finally:
        rt.close()


def test_ac_036_2_restart_resets_regime_and_no_proposal_until_confirmed_again(tmp_path):
    """supervise() reconstruye el runtime: RegimeState vuelve a RegimeState(); sin régimen confirmado no hay propuesta."""
    from swingpilot.engines.regime import RegimeEngine, RegimeState
    rt1, tr = _full(tmp_path, [_LowStrategy()], regime=RegimeEngine(_LowSpec()))
    try:
        rt1.start()
        log1 = _spy_cycle(rt1)
        _run_decisions(rt1, tr, 2)
        assert log1[0]["outcome"] != "PROPOSAL_EMITTED" and log1[1]["outcome"] == "PROPOSAL_EMITTED"
        assert rt1.production.last_regime_state.label == "LOW"
    finally:
        rt1.close()
    (tmp_path / "b").mkdir()
    rt2, tr2 = _full(tmp_path / "b", [_LowStrategy()], regime=RegimeEngine(_LowSpec()))
    try:
        assert rt2.production.last_regime_state is None             # reinicio: nada heredado del proceso anterior
        rt2.start()
        log2 = _spy_cycle(rt2)
        _run_decisions(rt2, tr2, 1)
        assert log2[0]["received"] is None and log2[0]["outcome"] != "PROPOSAL_EMITTED"
        assert log2[0]["returned"].label is None and rt2.production.last_regime_state != RegimeState(label="LOW")
        assert not rt2.service.store.in_states(("RISK_APPROVED", "AWAITING_AUTH"))      # ninguna solicitud
        _run_decisions(rt2, tr2, 1)
        assert log2[1]["outcome"] == "PROPOSAL_EMITTED"             # tras confirmar de nuevo, sí
    finally:
        rt2.close()


def test_obs1_failed_prereconcile_skips_decision_and_entry_but_keeps_protection(rt):
    rt.start()
    calls = []
    rt.production.tick = lambda: calls.append("tick")
    rt._decide = lambda: calls.append("decide")
    rt._execute_authorized = lambda: calls.append("entry")
    rt.recovery.tick = lambda: calls.append("recovery.tick")
    for outcome in (False, RuntimeError("x")):
        calls.clear()
        def rec(phase="PERIODIC", o=outcome):
            calls.append(phase)
            if isinstance(o, Exception):
                raise o
            return o if phase == "BEFORE_CYCLE" else True
        rt.recovery.reconcile = rec
        rt.run_once()
        assert calls == ["BEFORE_CYCLE", "tick", "AFTER_CYCLE", "recovery.tick"]
    calls.clear()
    rt.recovery.reconcile = lambda phase="PERIODIC": calls.append(phase) or True
    rt.run_once()
    assert "decide" in calls and "entry" in calls


# FEAT-043: un clock no invocable falla antes de tomar el candado o crear archivos
@pytest.mark.parametrize("bad", [None, NOW, "2026-12-10"])
def test_ac_043_3_non_callable_clock_rejected_before_any_side_effect(tmp_path, monkeypatch, bad):
    def no_lock(*a, **k):
        raise AssertionError("no debe tomarse el candado")

    stores = dict(audit_store=RiskAuditStore(tmp_path / "audit.db"), message_store=EventStore(tmp_path / "messages.db"))
    before = sorted(tmp_path.rglob("*"))
    monkeypatch.setattr(R, "ProcessLock", no_lock)
    with pytest.raises(TypeError, match="clock"):
        R.build_paper_runtime(data_dir=tmp_path / "data", owner_id=OWNER, chat_id="c1", clock=bad, sources=Sources(),
                              transport=Transport(), orchestrator=None, **stores)
    assert sorted(tmp_path.rglob("*")) == before and not (tmp_path / "data").exists()
