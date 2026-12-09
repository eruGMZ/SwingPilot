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
    return {"message": {"from": {"id": sender}, "chat": {"id": sender}, "text": text}}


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
