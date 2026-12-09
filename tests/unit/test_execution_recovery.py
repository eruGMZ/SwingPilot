"""FEAT-035 — reconciliación y recuperación (AC-035-1..4; TC-REC-002, 004..009, TC-AC-12).
SINTÉTICO: exchange simulado, mercado y velas falsos; sin red."""
import sys
from datetime import timedelta
from decimal import Decimal as D
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests" / "unit"))

from swingpilot.execution.exchange import OrderRejected  # noqa: E402
from swingpilot.execution.recovery import RecoveryEngine  # noqa: E402
from swingpilot.paper.market import Candle  # noqa: E402
from swingpilot.risk.account import DataUnavailable  # noqa: E402
from test_execution_exits import Exits  # noqa: E402
from test_operations import NOW, OWNER  # noqa: E402


class Candles:
    def __init__(self):
        self.items, self.fail = [], None

    def closed_candles(self, since):
        if self.fail:
            raise self.fail
        return [c for c in self.items if c.open_utc >= since]


class Rec(Exits):
    def __init__(self, tmp, fill=None):
        super().__init__(tmp)
        self.cs = Candles()
        self.r = RecoveryEngine(service=self.env.svc, exchange=self.ex, entry_engine=self.engine,
                                protection=self.prot, exits=self.x, candles=self.cs, notify=self.notes.append)

    def crash_in_entry(self):
        """El proceso muere tras enviar la compra y antes de confirmarla: nadie consulta ni adopta."""
        self.engine._reconcile = lambda *a, **k: None
        real = self.ex.submit_market
        def send(cid, side, qty):
            real(cid, side, qty)
            raise RuntimeError("caída")
        self.engine._exchange = type("X", (), {"__getattr__": lambda s, n: getattr(self.ex, n),
                                               "submit_market": staticmethod(send)})()
        oid = self.authorized()
        self.engine.execute_entry(oid)
        self.engine._exchange = self.ex
        return oid

    def orders(self):
        return [i for o in self.env.store.in_states(("ENTRY_PENDING", "POSITION_OPEN", "ENTRY_FILLED",
                                                      "EXIT_PENDING", "CLOSED"))
                for i in self.env.store.order_intents(o)]


@pytest.fixture
def r(tmp_path):
    return Rec(tmp_path)


def test_tc_rec_004_risk_approved_invalidated_without_orders(r):
    a = r.env.svc.submit(__import__("test_operations").proposal())["operation_id"]
    assert r.state(a) in ("PROPOSED", "RISK_APPROVED", "AWAITING_AUTH")
    rep = r.r.startup()
    assert r.state(a) == "INVALIDATED" and rep["invalidated"] == [a]
    assert r.ex.fills() == [] and r.ex.open_orders() == []


def test_authorized_invalidated_even_if_not_expired(r):
    b = r.authorized()
    r.r.startup()
    assert r.state(b) == "INVALIDATED" and "AUTHORIZATION_INVALIDATED" in r.env.types() and r.ex.fills() == []


def test_tc_rec_002_ac_12_b_crash_after_send_adopts_without_resend(r):
    oid = r.crash_in_entry()
    assert r.state(oid) == "ENTRY_PENDING" and len(r.ex.fills()) == 1
    rep = r.r.startup()
    assert rep["entries"][oid] == "ADOPTED" and r.state(oid) == "POSITION_OPEN"
    assert len(r.ex.fills()) == 1 and len(r.env.store.order_intents(oid)) == 1      # nunca dos órdenes
    assert [o.order_type for o in r.ex.open_orders()] == ["STOP_LOSS"]
    r.r.startup()
    assert len(r.ex.fills()) == 1 and len([o for o in r.ex.open_orders()]) == 1


def test_tc_rec_005_ac_035_2_no_order_invalidated_never_resent(r):
    oid = r.authorized()
    r.engine._exchange = type("X", (), {"__getattr__": lambda s, n: getattr(r.ex, n),
                                        "submit_market": staticmethod(lambda *a: (_ for _ in ()).throw(
                                            RuntimeError("caída antes de llegar")))})()
    r.engine.execute_entry(oid)
    r.engine._exchange = r.ex
    assert r.state(oid) == "ENTRY_PENDING" and r.ex.get_order(r.env.store.order_intents(oid)[0]["client_order_id"]) is None
    r.r.startup()
    assert r.state(oid) == "INVALIDATED" and r.ex.fills() == [] and r.ex.open_orders() == []


def test_tc_rec_006_ac_12_a_partial_adopts_cancels_remainder_and_stops(tmp_path):
    r = Rec(tmp_path)
    r.ex._fill_policy = lambda o: D("0.001") if o.side == "BUY" else o.quantity
    oid = r.crash_in_entry()
    order = r.ex.get_order(r.env.store.order_intents(oid)[0]["client_order_id"])
    assert order.filled_quantity == D("0.001") and r.state(oid) == "ENTRY_PENDING"
    r.r.startup()
    assert r.state(oid) == "POSITION_OPEN"
    assert [o.quantity for o in r.ex.open_orders()] == [D("0.001")]            # stop por lo ejecutado
    assert r.ex.get_order(order.client_order_id).status != "OPEN"


def test_tc_rec_007_ac_12_c_position_without_stop_gets_stop(r):
    oid = r.entered()
    r.drop_stop()
    assert r.stops() == []
    rep = r.r.startup()
    assert [o.order_type for o in r.ex.open_orders()] == ["STOP_LOSS"] and rep["protected"][oid] == "PROTECTED"
    assert "STOP_ORDER_PLACED" in r.env.types()


def test_tc_rec_008_exchange_silent_keeps_pending_desync_then_retries(r):
    oid = r.crash_in_entry()
    real = r.ex.get_order
    r.ex.get_order = lambda c: (_ for _ in ()).throw(DataUnavailable("sin respuesta"))
    rep = r.r.startup()
    assert rep["entries"][oid] == "UNVERIFIED" and r.state(oid) == "ENTRY_PENDING"
    assert "EXCHANGE_DESYNC" in r.env.states.states() and len(r.ex.fills()) == 1
    r.ex.get_order = real
    assert r.r.reconcile() is True and r.state(oid) == "POSITION_OPEN" and len(r.ex.fills()) == 1


def test_tc_rec_009_safe_mode_until_owner_confirms(r):
    r.entered()
    r.env.states._s["safe_mode"] = True          # proceso recién arrancado (REQ-G-038)
    r.r.startup()
    assert "STARTUP_RECONCILIATION_COMPLETED" in r.env.types() and any("Reconciliación" in n for n in r.notes)
    assert r.env.states.safe_mode and not r.env.states.entries_allowed()
    r.env.states.confirm_startup(OWNER)
    assert not r.env.states.safe_mode


def test_q62_stop_touched_while_stopped_fills_on_startup(r):
    oid = r.entered()
    r.cs.items = [Candle(NOW + timedelta(minutes=1), D("55000"), D("55000"), D("53000"), D("53500"))]
    r.env.clock.now = NOW + timedelta(minutes=4)
    r.r.startup()
    assert len(r.sells()) == 1 and r.ex.open_orders() == []
    assert r.state(oid) == "CLOSED"


def test_candles_unavailable_alerts_never_estimates(r):
    r.entered()
    r.cs.fail = DataUnavailable("vela con cierre anticipado")
    rep = r.r.startup()
    assert "CANDLES" in rep["failures"] and any("sin precios estimados" in n for n in r.notes)
    assert r.sells() == []


def test_foreign_open_order_is_desync_and_clears_on_success(r):
    oid = r.entered()
    r.drop_stop()
    r.ex.submit_stop_loss("ajena-1", r.qty(oid), D("40000"))
    assert r.r.reconcile("BEFORE_CYCLE") is False and "EXCHANGE_DESYNC" in r.env.states.states()
    assert any("sin intención local" in n for n in r.notes)
    r.ex.cancel("ajena-1")
    assert r.r.reconcile("AFTER_CYCLE") is True          # reconciliación correcta: evidencia registrada
    assert "EXCHANGE_DESYNC" in r.env.states.states()      # falta la confirmación del propietario (DEC-039)
    assert r.env.states._s["desync_release"]["reconciliation"]["source"].endswith("AFTER_CYCLE")
    r.env.states.confirm_desync_release(OWNER)
    assert "EXCHANGE_DESYNC" not in r.env.states.states()


def test_tick_runs_reconcile_every_5_minutes_with_position(r):
    r.entered()
    r.r.tick()
    first = r.r._last_reconcile
    r.env.clock.now += timedelta(minutes=2)
    r.r.tick()
    assert r.r._last_reconcile == first
    r.env.clock.now += timedelta(minutes=4)
    r.r.tick()
    assert r.r._last_reconcile > first


def test_uncertain_sale_reuses_same_id_never_a_second_sale(r):
    oid = r.entered()
    r.later()
    real = r.ex.submit_market
    state = {"n": 0}
    def flaky(cid, side, qty):
        state["n"] += 1
        raise RuntimeError("caída antes de llegar")
    r.ex.submit_market = flaky
    r.x.request_manual_exit(oid, "T")
    r.ex.submit_market = real
    r.market.price = D("53000")                      # bajo el stop: cierre protector
    r.prot.ensure_protected(oid)
    sells = [i for i in r.env.store.exit_intents(oid) if i["order_type"] == "MARKET"]
    assert len(sells) == 1 and len(r.sells()) == 1


# ---------------------------------------------------------------- correcciones QA (G1..G3, O1..O3)
def test_g1_unprotected_position_is_desync_and_never_success_evidence(r):
    oid = r.entered()
    r.drop_stop()
    r.proxy.fail["submit_stop_loss"] = [OrderRejected("no")] * 6
    r.proxy.fail["submit_oco"] = [OrderRejected("no")] * 6
    rep = r.r.startup()
    assert r.stops() == [] and "EXCHANGE_DESYNC" in r.env.states.states()
    assert rep["failures"] and any(oid in f for f in rep["failures"])
    assert "reconciliation" not in r.env.states._s["desync_release"]


def test_g1_verify_requires_covering_own_stop(r):
    oid = r.entered()
    assert r.r.reconcile() is True
    r.drop_stop()
    r.proxy.fail["submit_stop_loss"] = [OrderRejected("no")] * 6
    r.proxy.fail["submit_oco"] = [OrderRejected("no")] * 6
    assert r.r.reconcile() is False and any("sin stop propio" in n or "protección" in n for n in r.notes)


def to_exit_pending(r, oid, reason):
    r.env.svc.transition(oid, "EXIT_PENDING", reason)       # caída tras persistir EXIT_PENDING


def test_g2a_exit_pending_stop_alive_no_sale_returns_to_position_open_and_alerts_manual(r):
    oid = r.entered()
    to_exit_pending(r, oid, "salida manual (TELEGRAM)")
    r.r.startup()
    assert r.state(oid) == "POSITION_OPEN" and r.sells() == [] and len(r.stops()) == 1
    assert any("repite" in n for n in r.notes)


def test_g2a_non_manual_exit_returns_without_manual_alert(r):
    oid = r.entered()
    to_exit_pending(r, oid, "cierre protector")
    r.r.startup()
    assert r.state(oid) == "POSITION_OPEN" and not any("repite" in n for n in r.notes)


def test_g2b_sale_already_executed_closes(r):
    oid = r.entered()
    r.later()
    assert r.x.request_manual_exit(oid, "T") and r.state(oid) == "EXIT_PENDING"
    r.later()
    r.r.startup()
    assert r.state(oid) == "CLOSED" and len(r.sells()) == 1


def test_g2b_sale_intent_persisted_not_sent_completes_with_same_id(r):
    oid = r.entered()
    to_exit_pending(r, oid, "salida manual (TELEGRAM)")
    q = r.qty(oid)
    (cid,) = r.env.store.add_exit_intents(oid, [("MARKET", q, None)], "2026-12-03T12:00:00.000Z")
    r.later()
    r.r.startup()
    assert len(r.sells()) == 1 and r.ex.get_order(cid) is not None
    assert [i["client_order_id"] for i in r.env.store.exit_intents(oid) if i["order_type"] == "MARKET"] == [cid]
    assert r.ex.open_orders() == []


def test_g3_missing_stop_event_recorded_once_with_recovered_flag(tmp_path):
    r = Rec(tmp_path)
    r.engine._on_filled = lambda o, q: None                 # el proceso cae antes de proteger
    oid = r.entered()
    q = r.ex.fills()[0].quantity
    r.env.store.set_protection(oid, str(q), "54000")
    (cid,) = r.env.store.add_exit_intents(oid, [("STOP_LOSS", q, D("54000"))], "2026-12-03T12:00:00.000Z")
    r.ex.submit_stop_loss(cid, q, D("54000"))                # aceptado, sin evento
    assert "STOP_ORDER_PLACED" not in r.env.types()
    r.r.startup()
    assert r.env.types().count("STOP_ORDER_PLACED") == 1 and r.state(oid) == "POSITION_OPEN"
    r.r.startup()
    r.r.reconcile()
    assert r.env.types().count("STOP_ORDER_PLACED") == 1


def test_g3_o2_entry_events_recorded_once_without_duplicate_fills(r):
    oid = r.crash_in_entry()
    assert "ORDER_SUBMITTED" not in r.env.types()
    r.r.startup()
    r.r.startup()
    assert r.env.types().count("ORDER_SUBMITTED") == 1 and r.env.types().count("ORDER_FILLED") == 1
    assert r.state(oid) == "POSITION_OPEN" and len(r.ex.fills()) == 1


def test_o1_protection_actions_serialized_between_threads(r):
    """Los almacenes SQLite son de un solo hilo (check_same_thread): se prueba la exclusión mutua
    de _guarded con un cuerpo sustituido, no una venta real concurrente."""
    import threading, time
    inside, overlaps, calls = [0], [], []
    def body(oid, first):
        inside[0] += 1
        overlaps.append(inside[0])
        time.sleep(0.05)
        calls.append(oid)
        inside[0] -= 1
        return "NOTHING"
    r.prot._guarded_locked = body
    ts = [threading.Thread(target=lambda: r.prot.sell_position("x", "motivo")) for _ in range(3)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(calls) == 3 and max(overlaps) == 1          # nunca dos acciones a la vez


def test_o3_candle_failure_never_stops_protection_or_equity(r):
    oid = r.entered()
    r.drop_stop()
    r.cs.fail = RuntimeError("fallo inesperado de velas")
    seen = []
    r.x.update_equity = lambda: seen.append(1)
    r.r.tick()
    assert len(r.stops()) == 1 and seen == [1] and any("velas no disponibles" in n for n in r.notes)
    rep = r.r.startup()
    assert "CANDLES" in rep["failures"] or any("velas" in n for n in r.notes)


def test_obs2_unclean_startup_keeps_entry_lock_after_confirm_startup(r):
    r.entered()
    r.env.states._s["safe_mode"] = True
    r.cs.fail = DataUnavailable("vela con cierre anticipado")
    rep = r.r.startup()
    assert "CANDLES" in rep["failures"]
    r.env.states.confirm_startup(OWNER)
    assert not r.env.states.safe_mode
    assert "EXCHANGE_DESYNC" in r.env.states.states() and not r.env.states.entries_allowed()


def test_ac_037_4_failed_desync_activation_leaves_explicit_blocking_cause(r):
    """Arranque no limpio y la activación de EXCHANGE_DESYNC falla: no se silencia; queda causa explícita,
    aviso, fallo en el informe y reconcile() sigue devolviendo False hasta que la activación se logre."""
    r.entered()
    r.cs.fail = DataUnavailable("vela con cierre anticipado")
    real = r.env.states.activate_exchange_desync
    def boom(reason):
        raise RuntimeError("almacén de estado caído")
    r.env.states.activate_exchange_desync = boom
    rep = r.r.startup()
    assert "EXCHANGE_DESYNC no activado" in rep["failures"]
    assert r.r.blocking_cause and "no pudo activarse" in r.r.blocking_cause
    assert any(n.startswith("BLOQUEO:") for n in r.notes)
    assert r.r.reconcile("BEFORE_CYCLE") is False and r.r.blocking_cause      # sigue bloqueado y reintenta
    r.env.states.activate_exchange_desync = real
    assert r.r.reconcile("BEFORE_CYCLE") is False                              # esta vuelta activa la causa
    assert r.r.blocking_cause is None and "EXCHANGE_DESYNC" in r.env.states.states()
    assert not r.env.states.entries_allowed()


def test_obs2_block_alert_once_per_cause_and_retry_log_text(r, caplog):
    r.entered()
    r.cs.fail = DataUnavailable("vela con cierre anticipado")
    def boom(reason):
        raise RuntimeError("almacén de estado caído")
    r.env.states.activate_exchange_desync = boom
    caplog.set_level("DEBUG")
    r.r.startup()
    for _ in range(3):
        r.r.reconcile("BEFORE_CYCLE")
    assert len([n for n in r.notes if n.startswith("BLOQUEO:")]) == 1          # un aviso por causa
    msgs = [x.getMessage() for x in caplog.records if "EXCHANGE_DESYNC no activado" in x.getMessage()]
    assert "arranque no limpio" in msgs[0] and all("reintento" in m and "arranque no limpio" not in m for m in msgs[1:])
