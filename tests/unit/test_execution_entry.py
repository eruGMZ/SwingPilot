"""FEAT-032 — Execution Engine: entrada (AC-032-1..6; TC-AC-09, TC-AC-12(a), TC-REC-001/003)."""
import ast
import sqlite3
import sys
from datetime import timedelta
from decimal import Decimal as D
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests" / "unit"))

from swingpilot.execution.engine import EntryBlocked, EntryEngine  # noqa: E402
from swingpilot.operations import GateRejected, OperationStore  # noqa: E402
from swingpilot.operations.store import client_order_id  # noqa: E402
from swingpilot.paper.exchange import SimulatedExchange  # noqa: E402
from swingpilot.paper.market import Filters, Quote  # noqa: E402
from swingpilot.risk.manager import RiskConfig  # noqa: E402
from test_operations import NOW, OWNER, Env, _Prov  # noqa: E402
from test_risk_manager import proposal  # noqa: E402


class Market:
    def __init__(self, clock):
        self.clock, self.price, self.age, self.step = clock, D("55000"), timedelta(0), D("0.00001")
        self.min_qty = D("0.00001")

    def price_btc_usdt(self):
        if self.price is None:
            raise RuntimeError("sin precio")
        return Quote(self.price, self.clock() - self.age)

    def fx_usdt_mxn(self):
        return Quote(D("20"), self.clock())

    def instrument_filters(self):
        return Filters(self.step, self.min_qty, D("5"), self.clock())


class Rig:
    def __init__(self, tmp, fill=None, config=RiskConfig()):
        self.tmp, self.env, self.filled, self.notes = tmp, Env(tmp), [], []
        self.market = Market(self.env.clock)
        self.ex = SimulatedExchange(tmp / "exchange.db", market=self.market, run_mode=None,
                                    clock=self.env.clock, test_fill_policy=fill, config=config)
        self.ex.initialize(D("150"), {})
        self.account = _Prov("PAPER_LEDGER")
        self.engine = self.build()

    def build(self, exchange=None, **kw):
        return EntryEngine(service=self.env.svc, exchange=exchange or self.ex, market=self.market,
                           account_provider=self.account,
                           on_entry_filled=lambda o, q: self.filled.append((o, q)),
                           notify=self.notes.append, **kw)

    def authorized(self, **kw):
        kw.setdefault("entry_zone", {"min": 54500, "max": 55500})
        return self.env.authorized(proposal(**kw))["operation_id"]

    def state(self, oid):
        return self.env.store.get(oid)["state"]


@pytest.fixture
def rig(tmp_path):
    return Rig(tmp_path)


def test_full_fill(rig):
    oid = rig.authorized()
    assert rig.engine.execute_entry(oid)["state"] == "ENTRY_FILLED"
    cid = client_order_id(rig.env.store.get(oid)["record"]["proposal"]["correlation_id"], 1)
    assert len(cid) <= 36 and rig.env.store.order_intents(oid)[0]["client_order_id"] == cid
    order = rig.ex.get_order(cid)
    assert order.status == "FILLED"
    assert order.quantity <= D(rig.env.store.get(oid)["record"]["human_authorization"]["max_quantity"])
    assert order.quantity % rig.market.step == 0
    assert rig.filled == [(oid, order.quantity)]
    assert {"ORDER_SUBMITTED", "ORDER_FILLED", "OPERATION_STATE_CHANGED"} <= set(rig.env.types())
    assert "POSITION_OPEN" in rig.env.states.states()
    assert not rig.env.svc.check_position_divergence()
    with pytest.raises(EntryBlocked):
        rig.engine.execute_entry(oid)
    assert len(rig.ex.fills()) == 1


def test_coarser_step_never_rounds_up(rig):
    oid = rig.authorized()
    rig.market.step = D("0.0005")
    rig.engine.execute_entry(oid)
    assert rig.ex.fills()[0].quantity == D("0.0015")      # autorizado, a la baja


# ------------------------------------------------------------- TC-AC-09 (a–d) con el motor real
def test_tc_ac_09_a_without_authorization(rig):
    oid = rig.env.svc.submit(proposal())["operation_id"]
    with pytest.raises(EntryBlocked, match="no autorizada"):
        rig.engine.execute_entry(oid)
    assert rig.ex.fills() == []


def test_tc_ac_09_b_expired(rig):
    oid = rig.authorized()
    rig.env.clock.now = NOW + timedelta(minutes=30, seconds=1)
    with pytest.raises(GateRejected, match="vencida"):
        rig.engine.execute_entry(oid)
    assert rig.state(oid) == "INVALIDATED" and rig.ex.fills() == []


def test_tc_ac_09_c_authorization_of_another_proposal(rig):
    import json
    oid = rig.authorized()
    rec = rig.env.store.get(oid)["record"]
    rec["risk_approval"]["proposal_id"] = "otra"
    with rig.env.store._db:
        rig.env.store._db.execute("UPDATE operations SET record_json=? WHERE operation_id=?",
                                  (json.dumps(rec), oid))
    with pytest.raises(GateRejected, match="otra propuesta"):
        rig.engine.execute_entry(oid)
    assert rig.ex.fills() == []


def test_tc_ac_09_d_and_rec_001_restart_before_send(rig):
    oid = rig.authorized()
    rig.env.svc.startup_invalidate()
    with pytest.raises(EntryBlocked, match="INVALIDATED"):
        rig.engine.execute_entry(oid)
    assert rig.ex.fills() == [] and "AUTHORIZATION_INVALIDATED" in rig.env.types()


# ------------------------------------------------------------- sin orden
@pytest.mark.parametrize("change", [{"price": None}, {"age": timedelta(hours=1)}])
def test_stale_or_missing_price_keeps_authorized(rig, change):
    oid = rig.authorized()
    rig.market.__dict__.update(change)
    with pytest.raises(EntryBlocked):
        rig.engine.execute_entry(oid)
    assert rig.state(oid) == "AUTHORIZED" and rig.ex.fills() == []


def test_entry_zone_missing_invalidates(rig):
    oid = rig.authorized(entry_zone=None)
    with pytest.raises(EntryBlocked, match="zona"):
        rig.engine.execute_entry(oid)
    assert rig.state(oid) == "INVALIDATED" and rig.ex.fills() == []


# ------------------------------------------------------------- DEC-046
def sizing_events(rig, oid):
    return [e for e in rig.env.audit.by_operation(oid) if e["inputs"].get("stage") == "EXECUTION_REDUCTION"]


@pytest.mark.parametrize("zone,price,match", [
    ({"min": 56000, "max": 56100}, "55000", "zona"),
    ({"min": 55000, "max": 55500}, "55240", "autorizado")])      # mercado dentro, estimado fuera
def test_estimated_price_rejection_invalidates(rig, zone, price, match):
    oid = rig.authorized(entry_zone=zone)
    rig.market.price = D(price)
    with pytest.raises(EntryBlocked, match=match):
        rig.engine.execute_entry(oid)
    assert rig.state(oid) == "INVALIDATED" and rig.ex.fills() == []


def test_single_price_zone(rig):
    oid = rig.authorized(entry_zone={"min": 55000, "max": 55000})
    assert rig.engine.execute_entry(oid)["state"] == "ENTRY_FILLED"
    assert rig.notes == []


def test_zero_tolerance_and_tolerance_bounds(rig):
    rig.engine.close()
    for bad in (D("0.0051"), D("-0.001"), D("NaN"), 0.005):
        with pytest.raises(ValueError, match="tolerancia"):
            rig.build(zone_tolerance=bad)
    oid = rig.authorized(entry_zone={"min": 55000, "max": 55000})
    with pytest.raises(EntryBlocked, match="zona"):
        rig.build(zone_tolerance=D("0")).execute_entry(oid)


def test_price_above_authorized_sends_reduced_quantity(rig):
    oid = rig.authorized()
    rig.market.price = D("55100")
    maximum = D(rig.env.store.get(oid)["record"]["human_authorization"]["max_quantity"])
    assert rig.engine.execute_entry(oid)["state"] == "ENTRY_FILLED"
    q = rig.ex.fills()[0].quantity
    assert q < maximum and q * (55100 - 54000) <= maximum * 1000 < (q + rig.market.step) * 1100
    assert sizing_events(rig, oid)[0]["result"]["quantity"] == str(q) and rig.notes == []


def test_authorized_price_sends_full_quantity(rig):
    oid = rig.authorized()
    ha = rig.env.store.get(oid)["record"]["human_authorization"]
    rig.market.price = D(ha["price_limits"]["entry_max"])
    assert rig.engine.execute_entry(oid)["state"] == "ENTRY_FILLED"
    step = rig.market.step
    assert rig.ex.fills()[0].quantity == D(ha["max_quantity"]) // step * step
    assert sizing_events(rig, oid) == [] and rig.notes == []


def test_expiry_is_atomic_with_consumption(rig, monkeypatch):
    oid = rig.authorized()
    real = rig.engine._recheck

    def late(o, v):
        real(o, v)
        rig.env.clock.now = NOW + timedelta(minutes=30, seconds=1)
    monkeypatch.setattr(rig.engine, "_recheck", late)
    with pytest.raises(EntryBlocked, match="vencida"):
        rig.engine.execute_entry(oid)
    assert rig.state(oid) == "INVALIDATED" and rig.ex.fills() == []
    assert rig.env.store.order_intents(oid) == []


def test_post_fill_audit_failure_notifies_breach_and_reviews(tmp_path, monkeypatch):
    rig = Rig(tmp_path, config=RiskConfig(slippage_rate=D("0.008")))
    oid = rig.authorized()
    real = rig.engine._audit

    def audit(o, event_type, stage, *a):
        if stage == "POST_FILL":
            raise OSError
        real(o, event_type, stage, *a)
    monkeypatch.setattr(rig.engine, "_audit", audit)
    rig.engine.execute_entry(oid)
    assert len(rig.notes) == 1 and "precio medio" in rig.notes[0]
    assert "MANUAL_REVIEW" in rig.env.states.states()


def test_consumption_audit_failure_sends_nothing_and_reviews(rig, monkeypatch):
    oid = rig.authorized()

    def fail(*a):
        raise OSError
    monkeypatch.setattr(rig.env.svc, "_emit", fail)
    with pytest.raises(OSError):
        rig.engine.execute_entry(oid)
    assert rig.state(oid) == "ENTRY_PENDING" and rig.ex.fills() == []
    assert "MANUAL_REVIEW" in rig.env.states.states()


def test_position_registration_failure_reviews_and_protects(rig, monkeypatch):
    oid = rig.authorized()

    def fail(*a):
        raise OSError
    monkeypatch.setattr(rig.env.states, "on_position_opened", fail)
    with pytest.raises(OSError):
        rig.engine.execute_entry(oid)
    assert rig.filled and "MANUAL_REVIEW" in rig.env.states.states()


def test_protection_failure_notifies_and_reviews(rig):
    def fail(o, q):
        raise OSError
    rig.engine._on_filled = fail
    rig.engine.execute_entry(rig.authorized())
    assert "protección" in rig.notes[0] and "MANUAL_REVIEW" in rig.env.states.states()


def test_closed_engine_fails_closed(rig):
    oid = rig.authorized()
    rig.engine.close()
    rig.engine.close()
    with pytest.raises(EntryBlocked, match="cerrado"):
        rig.engine.execute_entry(oid)
    with pytest.raises(RuntimeError, match="cerrado"):
        rig.env.states.on_equity_update(D("2000"))


@pytest.mark.parametrize("error", ["timeout", "duplicate"])
@pytest.mark.parametrize("found", ["order", "none", "fails"])
def test_uncertain_submission_queries_once(rig, error, found):
    from swingpilot.execution.exchange import DuplicateClientOrderId
    kind = {"timeout": TimeoutError, "duplicate": DuplicateClientOrderId}[error]
    sends, queries = [], []

    class Uncertain:
        def submit_market(self, *a):
            sends.append(a)
            if found == "order":
                rig.ex.submit_market(*a)
            raise kind("x")

        def get_order(self, cid):
            queries.append(cid)
            if found == "fails":
                raise TimeoutError
            return rig.ex.get_order(cid)

        def fills(self, cid=None):
            return rig.ex.fills(cid)

    rig.engine.close()
    oid = rig.authorized()
    state = rig.build(Uncertain()).execute_entry(oid)["state"]
    adopted = found == "order" and error == "timeout"     # un id duplicado nunca se adopta
    assert len(sends) == 1 and len(queries) == (1 if error == "timeout" else 0)
    assert state == ("ENTRY_FILLED" if adopted else "ENTRY_PENDING")
    assert bool(rig.filled) is adopted
    assert ("EXCHANGE_DESYNC" in rig.env.states.states()) is (not adopted)


def test_reduced_quantity_below_filters_invalidates(rig):
    oid = rig.authorized()
    rig.market.price, rig.market.min_qty = D("55100"), D("0.0018")
    with pytest.raises(EntryBlocked, match="minQty"):
        rig.engine.execute_entry(oid)
    assert rig.state(oid) == "INVALIDATED" and rig.ex.fills() == []


def test_post_fill_breach_is_audited_and_notified(tmp_path):
    rig = Rig(tmp_path, config=RiskConfig(slippage_rate=D("0.008")))
    oid = rig.authorized()
    assert rig.engine.execute_entry(oid)["state"] == "ENTRY_FILLED"
    events = [e for e in rig.env.audit.by_operation(oid) if e["inputs"].get("stage") == "POST_FILL"]
    assert len(events) == 1 and len(rig.notes) == 1 and "precio medio" in rig.notes[0]
    assert len(rig.ex.fills()) == 1 and rig.env.states.active_locks() == []


def test_price_beyond_tolerance(rig):
    oid = rig.authorized()
    rig.market.price = D("54700")
    with pytest.raises(GateRejected, match="0.5"):
        rig.engine.execute_entry(oid)
    assert rig.ex.fills() == []


def test_budget_rechecked(rig):
    from dataclasses import replace
    oid = rig.authorized()
    state = rig.account.get_account_state()
    rig.account.get_account_state = lambda: replace(state, cash_usdt=D("110"))
    with pytest.raises(EntryBlocked, match="presupuesto|efectivo"):
        rig.engine.execute_entry(oid)
    assert rig.state(oid) == "INVALIDATED" and rig.ex.fills() == []


def test_lock_between_gate_and_consumption(rig, monkeypatch):
    oid = rig.authorized()
    real = rig.engine._recheck

    def locked(o, v):
        rig.env.states.activate_data_unavailable("caída")
        real(o, v)
    monkeypatch.setattr(rig.engine, "_recheck", locked)
    with pytest.raises(EntryBlocked, match="bloqueos"):
        rig.engine.execute_entry(oid)
    assert rig.state(oid) == "INVALIDATED" and rig.ex.fills() == []


# ------------------------------------------------------------- persistencia y caídas
def test_tc_rec_003_intent_write_failure_sends_nothing(rig):
    oid = rig.authorized()
    rig.env.store._db.execute("CREATE TRIGGER boom BEFORE INSERT ON order_intents "
                              "BEGIN SELECT RAISE(ABORT, 'disco'); END")
    with pytest.raises(sqlite3.IntegrityError):
        rig.engine.execute_entry(oid)
    assert rig.state(oid) == "AUTHORIZED" and rig.ex.fills() == []
    assert rig.env.store.order_intents(oid) == []


@pytest.mark.parametrize("sent", [False, True])
def test_crash_between_stores_leaves_intent_queryable(rig, tmp_path, sent):
    class Crash(BaseException):
        pass

    class Crashing:
        def submit_market(self, *a):
            if sent:
                rig.ex.submit_market(*a)
            raise Crash

    rig.engine.close()
    oid = rig.authorized()
    engine = rig.build(Crashing())
    with pytest.raises(Crash):
        engine.execute_entry(oid)
    reopened = OperationStore(tmp_path / "var" / "ops.db")
    assert reopened.get(oid)["state"] == "ENTRY_PENDING"
    cid = reopened.order_intents(oid)[0]["client_order_id"]
    assert (rig.ex.get_order(cid) is not None) is sent
    with pytest.raises(EntryBlocked):
        engine.execute_entry(oid)


@pytest.mark.parametrize("error,state", [("rejected", "ENTRY_FAILED"), ("data", "ENTRY_FAILED"),
                                         ("duplicate", "ENTRY_PENDING"), ("timeout", "ENTRY_PENDING")])
def test_submission_failures_never_resend(rig, error, state):
    from swingpilot.execution.exchange import DuplicateClientOrderId, OrderRejected
    from swingpilot.risk.account import DataUnavailable
    calls = []
    kinds = {"rejected": OrderRejected, "data": DataUnavailable,
             "duplicate": DuplicateClientOrderId, "timeout": TimeoutError}

    class Failing:
        def submit_market(self, *a):
            calls.append(a)
            raise kinds[error]("x")

        def get_order(self, cid):
            return None

    rig.engine.close()
    oid = rig.authorized()
    assert rig.build(Failing()).execute_entry(oid)["state"] == state
    assert len(calls) == 1 and rig.filled == []
    assert ("EXCHANGE_DESYNC" in rig.env.states.states()) is (state == "ENTRY_PENDING")


# ------------------------------------------------------------- TC-AC-12(a) parciales
def test_tc_ac_12_a_partial_fill_cancels_remainder(tmp_path):
    rig = Rig(tmp_path, fill=lambda o: D("0.001"))
    oid = rig.authorized()
    assert rig.engine.execute_entry(oid)["state"] == "ENTRY_FILLED"
    cid = rig.env.store.order_intents(oid)[0]["client_order_id"]
    assert rig.ex.get_order(cid).status == "CANCELED" and rig.filled == [(oid, D("0.001"))]
    assert {"ORDER_PARTIALLY_FILLED", "ORDER_CANCELLED"} <= set(rig.env.types())
    assert "ORDER_FILLED" not in rig.env.types()


def test_zero_fill_is_entry_failed(tmp_path):
    rig = Rig(tmp_path, fill=lambda o: D("0"))
    oid = rig.authorized()
    assert rig.engine.execute_entry(oid)["state"] == "ENTRY_FAILED" and rig.filled == []


def test_cancel_failure_keeps_pending_and_protects(tmp_path, monkeypatch):
    rig = Rig(tmp_path, fill=lambda o: D("0.001"))
    oid = rig.authorized()

    def fail(cid):
        raise TimeoutError
    monkeypatch.setattr(rig.ex, "cancel", fail)
    assert rig.engine.execute_entry(oid)["state"] == "ENTRY_PENDING"
    assert "EXCHANGE_DESYNC" in rig.env.states.states() and rig.filled == [(oid, D("0.001"))]
    monkeypatch.undo()
    rig.engine.cancel_pending_entries()                     # REQ-G-022 (2) sobre ENTRY_PENDING
    assert rig.state(oid) == "ENTRY_FILLED"


@pytest.mark.parametrize("partial,state", [(D("0.001"), "ENTRY_FILLED"), (D("0"), "ENTRY_FAILED")])
def test_cancel_pending_entries_on_open_order(tmp_path, partial, state):
    class Crash(BaseException):
        pass

    rig = Rig(tmp_path, fill=lambda o: partial)

    class CrashAfterSend:
        def submit_market(self, *a):
            rig.ex.submit_market(*a)
            raise Crash

        def __getattr__(self, name):
            return getattr(rig.ex, name)

    rig.engine.close()
    oid = rig.authorized()
    engine = rig.build(CrashAfterSend())
    with pytest.raises(Crash):
        engine.execute_entry(oid)
    cid = rig.env.store.order_intents(oid)[0]["client_order_id"]
    assert rig.state(oid) == "ENTRY_PENDING" and rig.ex.get_order(cid).status != "CANCELED"
    engine.cancel_pending_entries()
    assert rig.ex.get_order(cid).status == "CANCELED" and rig.state(oid) == state
    assert rig.filled == ([(oid, partial)] if partial else [])


@pytest.mark.parametrize("foreign", [{"side": "SELL"}, {"order_type": "STOP_LOSS"}, {"quantity": D("1")}])
@pytest.mark.parametrize("path", ["reconcile", "cancel_pending"])
def test_foreign_order_is_never_adopted_nor_cancelled(rig, foreign, path):
    from dataclasses import replace
    cancels = []

    class Crash(BaseException):
        pass

    class Foreign:
        def submit_market(self, *a):
            rig.ex.submit_market(*a)
            raise (TimeoutError if path == "reconcile" else Crash)

        def get_order(self, cid):
            return replace(rig.ex.get_order(cid), **foreign)

        def cancel(self, cid):
            cancels.append(cid)

        def fills(self, cid=None):
            return rig.ex.fills(cid)

    rig.engine.close()
    oid = rig.authorized()
    engine = rig.build(Foreign())
    if path == "reconcile":
        engine.execute_entry(oid)
    else:
        with pytest.raises(Crash):
            engine.execute_entry(oid)
        engine.cancel_pending_entries()
    assert rig.state(oid) == "ENTRY_PENDING" and rig.filled == [] and cancels == []
    assert "EXCHANGE_DESYNC" in rig.env.states.states()


def test_bookkeeping_failure_does_not_stop_protection(rig, monkeypatch):
    oid = rig.authorized()
    real = rig.env.svc._emit

    def emit(mtype, *a):
        if mtype.startswith("ORDER_"):
            raise OSError
        real(mtype, *a)

    def fail(*a):
        raise OSError
    monkeypatch.setattr(rig.env.svc, "_emit", emit)
    monkeypatch.setattr(rig.env.states, "on_failure_with_preserved_state", fail)
    assert rig.engine.execute_entry(oid)["state"] == "ENTRY_FILLED"
    assert len(rig.filled) == 1


def test_desync_failure_does_not_stop_protection(tmp_path, monkeypatch):
    rig = Rig(tmp_path, fill=lambda o: D("0.001"))
    oid = rig.authorized()

    def fail(*a):
        raise OSError
    monkeypatch.setattr(rig.ex, "cancel", fail)
    monkeypatch.setattr(rig.env.states, "activate_exchange_desync", fail)
    with pytest.raises(OSError):
        rig.engine.execute_entry(oid)
    assert rig.filled == [(oid, D("0.001"))] and rig.state(oid) == "ENTRY_PENDING"


# ------------------------------------------------------------- AC-032-6 y composición
def test_drawdown_lock_cancels_authorized_entry(rig):
    oid = rig.authorized()
    rig.env.states.on_equity_update(D("2000"))
    assert rig.state(oid) == "INVALIDATED"


def test_guards(rig):
    with pytest.raises(RuntimeError, match="mutador"):
        rig.build()
    rig.engine.close()
    with pytest.raises(ValueError, match="on_entry_filled"):
        EntryEngine(service=rig.env.svc, exchange=rig.ex, market=rig.market,
                    account_provider=rig.account, on_entry_filled=None, notify=print)


# ------------------------------------------------------------- AC-032-3 escaneo estático
SENDERS = {"submit_market", "submit_stop_loss", "submit_oco"}
MUTATORS = {"_insert", "_execute", "_save_wallet", "_wallet"}
REACHES = ("swingpilot.execution", "swingpilot.paper.exchange", "SimulatedExchange")


def senders(src: str) -> list[tuple[str, str]]:
    """(función contenedora, referencia) a un envío, a un mutador privado del simulador o a un
    acceso dinámico que podría alcanzar un exchange."""
    out = []
    reaches = any(r in src for r in REACHES)

    def dynamic(call) -> bool:
        name = getattr(call.func, "id", getattr(call.func, "attr", None))
        if name in ("attrgetter", "methodcaller"):
            args = call.args if name == "attrgetter" else call.args[:1]
            return not all(isinstance(a, ast.Constant) for a in args)
        if name == "getattr" and len(call.args) >= 2 and not isinstance(call.args[1], ast.Constant):
            return reaches or "exchange" in ast.unparse(call.args[0]).lower()
        return False

    def walk(node, fn):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            fn = node.name
        if isinstance(node, ast.Attribute) and node.attr in SENDERS:
            out.append((fn, node.attr))
        if isinstance(node, ast.Attribute) and node.attr == "cancel" and "exchange" in ast.unparse(node.value):
            out.append((fn, "cancel"))
        if isinstance(node, ast.Attribute) and node.attr in MUTATORS and (
                reaches or not (isinstance(node.value, ast.Name) and node.value.id == "self")):
            out.append((fn, node.attr))
        if isinstance(node, ast.Constant) and node.value in SENDERS | MUTATORS:
            out.append((fn, node.value))
        if isinstance(node, ast.Call) and dynamic(node):
            out.append((fn, "<dinámico>"))
        for child in ast.iter_child_nodes(node):
            walk(child, fn)
    walk(ast.parse(src), "")
    return out


def test_single_send_function():
    found = []
    for f in [*(ROOT / "src").rglob("*.py"), *(ROOT / "scripts").rglob("*.py")]:
        if f.relative_to(ROOT).as_posix() != "src/swingpilot/paper/exchange.py":
            found += [(f.name, *hit) for hit in senders(f.read_text())]
    # entrada: un envío y la cancelación del remanente; protección: todo en su `_send`
    assert sorted(found) == [
        ("engine.py", "_send", "submit_market"), ("engine.py", "_settle", "cancel"),
        ("protection.py", "_send", "cancel"), ("protection.py", "_send", "submit_market"),
        ("protection.py", "_send", "submit_oco"), ("protection.py", "_send", "submit_stop_loss")]
    assert senders("def x():\n e.submit_oco()\n getattr(e, 'submit_market')\n") == [
        ("x", "submit_oco"), ("x", "submit_market")]
    for bad in ("self._exchange.cancel(c)", "getattr(self._exchange, n)(1)", "attrgetter(n)(e)", "methodcaller(n)(e)",
                "ex._execute(o)", "ex._save_wallet(w)",
                "from swingpilot.execution.engine import x\ngetattr(a, n)"):
        assert senders(bad), bad
    assert senders("self._insert(1)\ngetattr(a, name)\n") == []
