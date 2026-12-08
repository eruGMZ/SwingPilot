"""FEAT-033 — stops y cierre protector (AC-033-1..5; TC-STOP-001..012).

SINTÉTICO todo lo que dependa de Binance: exchange simulado y mercado falso."""
import sys
from datetime import timedelta
from decimal import Decimal as D
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests" / "unit"))

from swingpilot.execution.exchange import DuplicateClientOrderId, OrderRejected  # noqa: E402
from swingpilot.execution.protection import ProtectionEngine  # noqa: E402
from swingpilot.paper.market import Candle  # noqa: E402
from test_execution_entry import Rig  # noqa: E402
from test_operations import NOW, OWNER  # noqa: E402

STOP = D("54000")


class Proxy:
    """Exchange con fallos inyectables por método; `log` conserva las llamadas de escritura."""

    def __init__(self, ex):
        self.ex, self.fail, self.log, self.before = ex, {}, [], None

    def __getattr__(self, name):
        real = getattr(self.ex, name)

        def call(*a, **kw):
            if name.startswith("submit") or name == "cancel":
                self.log.append(name)
                if self.before:
                    self.before(name, a, kw)
            if self.fail.get(name):
                error = self.fail[name].pop(0)
                if error is not None:
                    raise error
            return real(*a, **kw)
        return call


class Stops(Rig):
    def __init__(self, tmp, fill=None):
        super().__init__(tmp, fill=fill)
        self.exits, self.proxy = [], Proxy(self.ex)
        self.guard = self.protection()
        self.engine.close()
        self.engine = self.build()

    def protection(self):
        return ProtectionEngine(service=self.env.svc, exchange=self.proxy, market=self.market,
                                notify=self.notes.append, on_exit_filled=self.exits.append)

    def build(self, exchange=None, **kw):
        engine = super().build(exchange, **kw)
        if hasattr(self, "guard"):
            engine._on_filled = self.guard.on_entry_filled
        return engine

    def entered(self, **kw):
        oid = self.authorized(**kw)
        self.engine.execute_entry(oid)
        return oid

    def stops(self):
        return [o for o in self.ex.open_orders() if o.order_type == "STOP_LOSS"]

    def qty(self, oid):
        return D(self.env.store.protection(oid)[0])

    def drop_stop(self):
        self.ex.cancel(self.stops()[0].client_order_id)

    def candle(self, o, h, low, c, minutes=1):
        opened = NOW + timedelta(minutes=minutes)
        self.env.clock.now = opened + timedelta(minutes=1)
        return self.ex.process_candle(Candle(opened, D(o), D(h), D(low), D(c)))

    def sells(self):
        return [f for f in self.ex.fills() if f.side == "SELL"]


@pytest.fixture
def s(tmp_path):
    return Stops(tmp_path)


def locks(rig):
    return rig.env.states.active_locks()


# --------------------------------------------------------------- colocación
def test_tc_stop_001_and_011_single_stop(s):
    oid = s.entered(take_profit_price=None)
    (order,) = s.ex.open_orders()
    assert (order.order_type, order.quantity, order.level_price, order.oco_id) == (
        "STOP_LOSS", s.ex.fills()[0].quantity, STOP, None)
    assert s.state(oid) == "POSITION_OPEN" and "STOP_ORDER_PLACED" in s.env.types()
    assert s.env.store.order_intents(oid)[-1]["side"] == "BUY"
    assert order.client_order_id == s.env.store.exit_intents(oid)[0]["client_order_id"]


def test_tc_stop_002_partial_entry(tmp_path):
    s = Stops(tmp_path, fill=lambda o: D("0.001") if o.side == "BUY" else o.quantity)
    s.entered()
    assert [o.quantity for o in s.stops()] == [D("0.001")]


def test_tc_stop_009_010_oco_and_one_leg_cancels_other(s):
    oid = s.entered(take_profit_price=58000)
    assert [o.order_type for o in s.ex.open_orders()] == ["STOP_LOSS", "TAKE_PROFIT"]
    assert s.stops()[0].level_price == STOP and s.stops()[0].oco_id
    s.candle("55000", "55100", "53900", "53950")
    assert s.ex.open_orders() == [] and s.ex.balances().btc_total == 0
    assert s.guard.ensure_protected(oid) == "EXITED"
    assert s.state(oid) == "EXIT_PENDING" and s.exits == [oid]
    s.guard.ensure_protected(oid)
    assert len(s.sells()) == 1 and s.env.types().count("ORDER_FILLED") == 2     # compra y venta


def test_tc_stop_003_stopped_system(s):
    oid = s.entered()
    del s.guard
    s.candle("54500", "54600", "53900", "54000")
    assert len(s.sells()) == 1
    assert s.protection().ensure_protected(oid) == "EXITED" and s.exits == [oid]


def test_tc_stop_012_a_gap_records_slippage(s):
    oid = s.entered()
    s.candle("53000", "53100", "52900", "53000")
    assert s.sells()[0].price < D("53000")
    s.guard.ensure_protected(oid)
    assert any("sobre la reserva" in n for n in s.notes)


def test_tc_stop_004_failure_blocks_and_notifies(s):
    s.proxy.fail["submit_stop_loss"] = [OrderRejected("no")]
    oid = s.entered()
    assert s.stops() == [] and s.state(oid) == "ENTRY_FILLED"
    assert "STOP_ORDER_FAILED" in s.env.types() and "MANUAL_REVIEW" in locks(s) and s.notes
    assert s.guard.ensure_protected(oid) == "PROTECTED"          # recolocado con id nuevo
    ids = [i["client_order_id"] for i in s.env.store.exit_intents(oid)]
    assert len(set(ids)) == 2 and s.stops()[0].client_order_id == ids[1]


def test_oco_rejected_falls_back_to_single_stop(s):
    s.proxy.fail["submit_oco"] = [OrderRejected("no")]
    s.entered(take_profit_price=58000)
    assert [o.order_type for o in s.ex.open_orders()] == ["STOP_LOSS"]
    assert "STOP_ORDER_FAILED" in s.env.types() and "MANUAL_REVIEW" in locks(s)
    assert any("TAKE-PROFIT falló" in n and "STOP está ACTIVO" in n for n in s.notes)
    assert not any("STOP_ORDER_FAILED" in n for n in s.notes)


def test_duplicate_id_never_adopted(s):
    s.proxy.fail["submit_stop_loss"] = [DuplicateClientOrderId("x")]
    s.entered(take_profit_price=None)
    assert "EXCHANGE_DESYNC" in locks(s) and s.stops() == []


def test_uncertain_placement_adopts_matching_order(s):
    def lose(name, a, kw):
        if name == "submit_stop_loss":
            s.ex.submit_stop_loss(*a)
            raise TimeoutError()
    s.proxy.before = lose
    oid = s.entered(take_profit_price=None)
    assert len(s.stops()) == 1 and s.state(oid) == "POSITION_OPEN" and "EXCHANGE_DESYNC" not in locks(s)


# --------------------------------------------------------------- hook (obligación FEAT-032)
def test_hook_idempotent_never_shrinks_and_grows(s):
    oid = s.entered(take_profit_price=None)
    full = s.qty(oid)
    s.guard.on_entry_filled(oid, full)
    assert len(s.env.store.exit_intents(oid)) == 1 and "EXCHANGE_DESYNC" not in locks(s)
    s.guard.on_entry_filled(oid, D("0.001"))
    assert [o.quantity for o in s.stops()] == [full] and s.qty(oid) == full
    assert "EXCHANGE_DESYNC" in locks(s) and any("se conserva la mayor" in n for n in s.notes)
    s.drop_stop()
    s.env.store.set_protection(oid, "0.001", str(STOP))
    s.guard.on_entry_filled(oid, full)
    assert [o.quantity for o in s.stops()] == [full]


def test_hook_reentrant(s):
    seen = []

    def again(name, a, kw):
        if name == "submit_stop_loss" and not seen:
            seen.append(1)
            s.guard.on_entry_filled(s.oid, D("0.001"))
    s.proxy.before = again
    s.oid = s.authorized(take_profit_price=None)
    s.engine.execute_entry(s.oid)
    assert [o.quantity for o in s.stops()] == [s.qty(s.oid)] and s.qty(s.oid) > D("0.001")


def test_loop_exhausted_warns(s):
    oid = s.entered(take_profit_price=None)
    s.guard._run = lambda o: s.guard._dirty.add(o) or "PROTECTED"
    s.guard.ensure_protected(oid)
    assert any("3 pasadas" in n for n in s.notes)


def test_exit_never_reported_as_nothing(s):
    oid = s.entered(take_profit_price=None)

    def close(o):
        s.env.svc.transition(o, "CLOSED", "FEAT-034")
        s.guard.ensure_protected(o)
    s.guard._on_exit = close
    s.candle("54500", "54600", "53900", "54000")
    assert s.guard.ensure_protected(oid) == "EXITED" and s.state(oid) == "CLOSED"


@pytest.mark.parametrize("foreign", [False, True])
def test_oversell(s, foreign):
    oid = s.entered(take_profit_price=None)
    full = s.qty(oid)
    if foreign:       # la orden con nuestro id no coincide con su intención, pero vendió
        s.candle("54500", "54600", "53900", "54000")
        s.env.store._db.execute("UPDATE order_intents SET quantity='1' WHERE side='SELL'")
        s.env.store._db.commit()
    else:
        s.candle("54500", "54600", "53900", "54000")
    s.env.store.set_protection(oid, str(full / 2), str(STOP))
    assert s.guard.ensure_protected(oid) == "EXITED" and s.exits == [oid]
    assert {"EXCHANGE_DESYNC", "MANUAL_REVIEW"} <= set(locks(s)) and any("SOBREVENTA" in n for n in s.notes)


def pending(s):
    oid = s.authorized(take_profit_price=None)
    s.engine._on_filled = lambda o, q: None
    s.engine._settle = lambda *a: None
    s.engine.execute_entry(oid)
    assert s.guard.ensure_protected(oid) == "PROTECTED"
    s.drop_stop()
    s.market.price = D("53000")
    s.proxy.log.clear()
    return oid


def test_entry_pending_terminal_entry_sells(s):
    oid = pending(s)
    assert s.guard.ensure_protected(oid) == "EXITED" and s.state(oid) == "EXIT_PENDING"
    assert s.proxy.log == ["submit_market"] and [f.quantity for f in s.sells()] == [s.qty(oid)]
    assert oid in s.env.states._s["initial_stops"]          # on_position_opened


def test_entry_pending_unverifiable_does_not_sell(s):
    oid = pending(s)
    entry = s.env.store.order_intents(oid)[-1]["client_order_id"]
    real = s.guard._get

    def get(cid):
        if cid == entry:
            s.proxy.fail["get_order"] = [TimeoutError()]
        return real(cid)
    s.guard._get = get
    assert s.guard.ensure_protected(oid) == "UNPROTECTED" and s.state(oid) == "ENTRY_PENDING"
    assert s.proxy.log == ["cancel"] and s.sells() == []
    assert {"EXCHANGE_DESYNC", "MANUAL_REVIEW"} <= set(locks(s))


# --------------------------------------------------------------- modificación
def test_tc_stop_005_012_b_replace(s):
    oid = s.entered(take_profit_price=58000)
    assert s.guard.adjust_stop(oid, D("54500"))
    assert [o.level_price for o in s.stops()] == [D("54500")] and len(s.ex.open_orders()) == 2
    assert "STOP_ORDER_REPLACED" in s.env.types()


@pytest.mark.parametrize("level", ["53000", "54000", "54500"])
def test_never_lowers(s, level):
    oid = s.entered(take_profit_price=None)
    assert s.guard.adjust_stop(oid, D("54600"))
    before = s.stops()
    assert not s.guard.adjust_stop(oid, D(level)) and s.stops() == before


def test_adjustment_not_applicable_keeps_stop(s):
    oid = s.entered(take_profit_price=None)
    before = s.stops()
    assert not s.guard.adjust_stop(oid, D("55500"))
    s.market.price = None
    assert not s.guard.adjust_stop(oid, D("54500")) and s.stops() == before


def test_nothing_between_cancel_and_place(s):
    oid = s.entered(take_profit_price=None)
    s.proxy.log.clear()
    steps = []
    real = s.ex.process_candle
    s.ex.process_candle = lambda c: steps.append("candle") or real(c)
    s.proxy.before = lambda name, a, kw: steps.append((name, s.env.clock.now))
    assert s.guard.adjust_stop(oid, D("54500"))
    assert [x[0] for x in steps] == ["cancel", "submit_stop_loss"] and steps[0][1] == steps[1][1]


def current_stop(s, oid):
    return s.env.states._s.get("current_stops", {}).get(oid)


def test_current_stop_recorded_only_when_applied(s):
    oid = s.entered(take_profit_price=None)
    assert not s.guard.adjust_stop(oid, D("55500")) and current_stop(s, oid) is None
    s.proxy.fail["cancel"] = [TimeoutError()]
    assert not s.guard.adjust_stop(oid, D("54500"))
    assert current_stop(s, oid) is None and D(s.env.store.protection(oid)[1]) == STOP
    assert s.guard.adjust_stop(oid, D("54500")) and current_stop(s, oid) == "54500"
    s.proxy.fail["submit_stop_loss"] = [OrderRejected("no")]
    assert not s.guard.adjust_stop(oid, D("54600")) and current_stop(s, oid) == "54500"


# --------------------------------------------------------------- segunda capa (DEC-047 punto 3)
def minute(n, low):
    return Candle(NOW + timedelta(minutes=n), D("54500"), D("54600"), D(low), D("54500"))


def test_second_layer_fires_when_fill_withheld(tmp_path):
    s = Stops(tmp_path, fill=lambda o: D(0) if o.order_type == "STOP_LOSS" else o.quantity)
    oid = s.entered(take_profit_price=None)
    hit, after = minute(1, "53900"), minute(2, "54400")
    s.candle("54500", "54600", "53900", "54500", minutes=1)
    s.proxy.log.clear()
    assert s.guard.check_stop_not_executed(oid, [hit]) == "PROTECTED"          # falta la siguiente
    assert s.guard.check_stop_not_executed(oid, [hit, after]) == "PROTECTED"   # aún sin cerrar
    s.env.clock.now = NOW + timedelta(minutes=3)
    assert s.guard.check_stop_not_executed(oid, [minute(-1, "53900"), after]) == "PROTECTED"
    assert s.proxy.log == []
    assert s.guard.check_stop_not_executed(oid, [hit, after]) == "EXITED"
    assert s.proxy.log == ["cancel", "submit_market"] and s.exits == [oid] and len(s.sells()) == 1
    assert "PROTECTIVE_CLOSE_SUBMITTED" in s.env.types() and "MANUAL_REVIEW" in locks(s)
    assert any("sin ejecución" in n for n in s.notes)


def test_second_layer_never_fires_with_real_simulator(s):
    oid = s.entered(take_profit_price=None)
    s.candle("54500", "54600", "53900", "54500", minutes=1)
    s.candle("54500", "54600", "54400", "54500", minutes=2)
    s.proxy.log.clear()
    assert s.guard.check_stop_not_executed(oid, [minute(1, "53900"), minute(2, "54400")]) == "EXITED"
    assert s.proxy.log == [] and len(s.sells()) == 1 and "PROTECTIVE_CLOSE_SUBMITTED" not in s.env.types()


def second_stop(s, oid, level):
    """Stop propio adicional abierto (colocación incierta aparecida tarde)."""
    qty = s.qty(oid)
    with s.ex._tx():
        w = s.ex._wallet()
        w.btc_free += qty
        s.ex._save_wallet(w)
    cid = s.env.store.add_exit_intents(oid, [("STOP_LOSS", qty, D(level))], "x")[0]
    s.ex.submit_stop_loss(cid, qty, D(level))
    return cid


@pytest.mark.parametrize("fails", [False, True])
def test_only_one_own_stop_survives(s, fails):
    oid = s.entered(take_profit_price=58000)
    cid = second_stop(s, oid, "54500")
    if fails:
        s.proxy.fail["cancel"] = [TimeoutError()]
    assert s.guard.ensure_protected(oid) == "PROTECTED"
    if fails:
        assert len(s.stops()) == 2 and {"EXCHANGE_DESYNC", "MANUAL_REVIEW"} <= set(locks(s))
    else:
        assert [o.client_order_id for o in s.ex.open_orders()] == [cid]


def test_oco_pair_of_adopted_stop_is_kept(s):
    oid = s.entered(take_profit_price=58000)
    second_stop(s, oid, "53000")
    assert s.guard.ensure_protected(oid) == "PROTECTED"
    assert [o.order_type for o in s.ex.open_orders()] == ["STOP_LOSS", "TAKE_PROFIT"]
    assert s.stops()[0].level_price == STOP


def test_second_layer_covers_partly_filled_stuck_stop(tmp_path):
    done = []

    def fill(o):
        if o.order_type != "STOP_LOSS":
            return o.quantity
        done.append(1)
        return D("0.0005") if len(done) == 1 else D(0)
    s = Stops(tmp_path, fill=fill)
    oid = s.entered(take_profit_price=None)
    s.candle("54500", "54600", "53900", "54500", minutes=1)
    assert s.stops()[0].filled_quantity == D("0.0005")
    s.env.clock.now = NOW + timedelta(minutes=3)
    assert s.guard.check_stop_not_executed(oid, [minute(1, "53900"), minute(2, "54400")]) == "EXITED"
    assert sum(f.quantity for f in s.sells()) == s.qty(oid)


def unsettled(s):
    oid = s.authorized(take_profit_price=None)
    s.engine._on_filled = lambda o, q: None
    s.engine._settle = lambda *a: None
    s.engine.execute_entry(oid)
    assert s.guard.ensure_protected(oid) == "PROTECTED"
    return oid


def blind_entry(s, oid):
    entry = s.env.store.order_intents(oid)[-1]["client_order_id"]
    real = s.guard._get

    def get(cid):
        if cid == entry:
            s.proxy.fail["get_order"] = [TimeoutError()]
        return real(cid)
    s.guard._get = get


@pytest.mark.parametrize("verifiable", [True, False])
def test_sold_while_entry_pending(s, verifiable):
    oid = unsettled(s)
    s.candle("54500", "54600", "53900", "54000")
    if not verifiable:
        blind_entry(s, oid)
    assert s.guard.ensure_protected(oid) == "EXITED"
    if verifiable:
        assert s.state(oid) == "EXIT_PENDING" and s.exits == [oid]
    else:
        assert s.state(oid) == "ENTRY_PENDING" and s.exits == [] and "MANUAL_REVIEW" in locks(s)


@pytest.mark.parametrize("verifiable", [True, False])
def test_second_layer_entry_pending(tmp_path, verifiable):
    s = Stops(tmp_path, fill=lambda o: D(0) if o.order_type == "STOP_LOSS" else o.quantity)
    oid = unsettled(s)
    s.candle("54500", "54600", "53900", "54500", minutes=1)
    s.env.clock.now = NOW + timedelta(minutes=3)
    if not verifiable:
        blind_entry(s, oid)
    s.proxy.log.clear()
    result = s.guard.check_stop_not_executed(oid, [minute(1, "53900"), minute(2, "54400")])
    if verifiable:
        assert result == "EXITED" and s.proxy.log == ["cancel", "submit_market"] and s.exits == [oid]
    else:
        assert result == "PROTECTED" and len(s.stops()) == 1 and s.sells() == []
        assert s.proxy.log == ["cancel"] and "EXCHANGE_DESYNC" in locks(s)      # solo la compra


def test_replace_failure_restores(s):
    oid = s.entered(take_profit_price=None)
    s.proxy.fail["submit_stop_loss"] = [OrderRejected("no")]
    assert not s.guard.adjust_stop(oid, D("54500"))
    assert [o.level_price for o in s.stops()] == [STOP] and any("restaurado" in n for n in s.notes)
    assert D(s.env.store.protection(oid)[1]) == STOP


def test_replace_and_restore_fail_with_price_crossed_closes(s):
    oid = s.entered(take_profit_price=None)

    def crash(name, a, kw):
        if name == "submit_stop_loss":
            s.market.price = D("53900")
    s.proxy.before = crash
    assert not s.guard.adjust_stop(oid, D("54500"))
    assert len(s.sells()) == 1 and s.ex.balances().btc_total == 0 and s.exits == [oid]


def test_cancel_failure_does_not_double_place(s):
    oid = s.entered(take_profit_price=None)
    s.proxy.fail["cancel"] = [TimeoutError()]
    assert not s.guard.adjust_stop(oid, D("54500"))
    assert [o.level_price for o in s.stops()] == [STOP] and "MANUAL_REVIEW" in locks(s)


# --------------------------------------------------------------- cierre protector
def test_tc_stop_006_missing_stop_replaced(s):
    oid = s.entered()
    s.drop_stop()
    assert s.guard.ensure_protected(oid) == "PROTECTED" and len(s.stops()) == 1 and s.sells() == []


@pytest.mark.parametrize("price", ["54000", "53000"])
def test_tc_stop_007_protective_close(s, price):
    oid = s.entered()
    s.drop_stop()
    s.market.price = D(price)
    states = []
    s.proxy.before = lambda name, a, kw: states.append((s.state(oid), s.env.store.exit_intents(oid)[-1]["order_type"]))
    assert s.guard.ensure_protected(oid) == "EXITED"
    assert states == [("EXIT_PENDING", "MARKET")]
    assert [f.quantity for f in s.sells()] == [s.qty(oid)]
    assert "PROTECTIVE_CLOSE_SUBMITTED" in s.env.types() and "MANUAL_REVIEW" in locks(s)
    s.guard.ensure_protected(oid)
    s.guard.on_entry_filled(oid, s.qty(oid))
    assert len(s.sells()) == 1


def test_stop_rejected_because_crossed_closes(s):
    def crash(name, a, kw):
        if name == "submit_stop_loss":
            s.market.price = D("53900")
    s.proxy.before = crash
    oid = s.entered(take_profit_price=None)
    assert len(s.sells()) == 1 and s.state(oid) == "EXIT_PENDING"


@pytest.mark.parametrize("error", [OrderRejected("no"), TimeoutError()])
def test_close_failure_no_resend_in_same_call(s, error):
    oid = s.entered(take_profit_price=None)
    s.drop_stop()
    s.market.price = D("53000")
    s.proxy.log.clear()
    s.proxy.fail["submit_market"] = [error]
    assert s.guard.ensure_protected(oid) == "UNPROTECTED"
    assert s.proxy.log == ["submit_market"] and s.state(oid) == "EXIT_PENDING"
    s.market.price = D("55000")                  # (a): vuelve a protegerse
    assert s.guard.ensure_protected(oid) == "PROTECTED" and s.state(oid) == "POSITION_OPEN"


def test_partial_close_never_sells_twice(tmp_path):
    s = Stops(tmp_path, fill=lambda o: D("0.001") if o.side == "SELL" else o.quantity)
    oid = s.entered(take_profit_price=None)
    s.drop_stop()
    s.market.price = D("53000")
    assert s.guard.ensure_protected(oid) == "CLOSE_SUBMITTED"
    assert s.guard.ensure_protected(oid) == "CLOSE_SUBMITTED" and len(s.sells()) == 1


def test_tc_stop_008_no_price(s):
    oid = s.entered(take_profit_price=None)
    s.drop_stop()
    s.market.price = None
    assert s.guard.ensure_protected(oid) == "PROTECTED"
    assert "DATA_UNAVAILABLE" in locks(s) and len(s.stops()) == 1 and s.sells() == [] and s.notes


def test_no_price_and_placement_fails_never_sells(s):
    oid = s.entered(take_profit_price=None)
    s.drop_stop()
    s.market.price = None
    s.proxy.fail["submit_stop_loss"] = [OrderRejected("no")]
    assert s.guard.ensure_protected(oid) == "UNPROTECTED" and s.sells() == []


def test_unqueryable_order_does_not_act(s):
    oid = s.entered()
    s.proxy.log.clear()
    s.proxy.fail["get_order"] = [TimeoutError()]
    assert s.guard.ensure_protected(oid) == "UNPROTECTED"
    assert s.proxy.log == [] and "EXCHANGE_DESYNC" in locks(s)


def test_intent_write_failure_sends_nothing(s, monkeypatch):
    def boom(*a):
        raise OSError("disco")
    monkeypatch.setattr(s.env.store, "add_exit_intents", boom)
    s.entered()
    assert s.proxy.log == [] and "MANUAL_REVIEW" in locks(s)


# --------------------------------------------------------------- AC-033-5 y guardas
def test_protection_under_every_lock_and_safe_mode(s):
    oid = s.entered(take_profit_price=None)
    s.env.states.activate_data_unavailable("x")
    s.env.states.activate_exchange_desync("x")
    s.env.states.on_failure_with_preserved_state(oid, "x", "x")
    s.env.states._s["safe_mode"] = True
    assert s.guard.adjust_stop(oid, D("54500"))
    s.drop_stop()
    s.market.price = D("53000")
    assert s.guard.ensure_protected(oid) == "EXITED"


def test_mandatory_hooks(s):
    with pytest.raises(ValueError, match="on_exit_filled"):
        ProtectionEngine(service=s.env.svc, exchange=s.ex, market=s.market, notify=print, on_exit_filled=None)
    assert s.guard.ensure_protected("inexistente") == "NOTHING" and OWNER
