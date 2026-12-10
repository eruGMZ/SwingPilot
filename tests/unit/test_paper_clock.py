"""Frescura contra un reloj leído DESPUÉS del dato (FEAT-041). Todo SINTÉTICO, sin red: cada
llamada al reloj devuelve un instante posterior, como en producción."""
import sys
from datetime import timedelta
from decimal import Decimal as D
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests" / "unit"))

import test_operations  # noqa: E402
from swingpilot.execution.exits import ExitEngine  # noqa: E402
from swingpilot.paper.account import PaperAccountProvider, initialize_paper_account  # noqa: E402
from swingpilot.paper.exchange import SimulatedExchange  # noqa: E402
from swingpilot.paper.market import Filters, Quote, read_filters, read_fx, read_price  # noqa: E402
from swingpilot.risk.account import DataUnavailable  # noqa: E402
from swingpilot.risk.manager import RiskManager, _check_account  # noqa: E402
from test_execution_stops import Stops  # noqa: E402
from test_operations import Clock  # noqa: E402
from test_risk_manager import proposal  # noqa: E402

TICK = timedelta(milliseconds=1)


@pytest.fixture(autouse=True)
def advancing_clock(monkeypatch):
    running = [True]

    def tick(self):
        if running[0]:
            self.now += TICK
        return self.now

    monkeypatch.setattr(Clock, "__call__", tick)
    return running


class Paper(Stops):
    """Motores reales con la cuenta de Paper real (sus saldos se fechan al leerlos)."""

    def __init__(self, tmp):
        super().__init__(tmp)
        self.ex2 = SimulatedExchange(tmp / "paper.db", market=self.market, run_mode="PAPER",
                                     clock=self.env.clock)
        initialize_paper_account(self.ex2, self.market, self.env.audit, self.env.clock)
        self.account = PaperAccountProvider(self.ex2, self.market, self.env.audit, self.env.clock)


def test_account_state(tmp_path):
    p = Paper(tmp_path)
    state = p.account.get_account_state()
    assert state.btc_total == 0 and state.cash_usdt == D("150")
    assert _check_account(p.account, p.env.clock, "PAPER", p.ex2.config).cash_usdt == D("150")


def use_paper_account(monkeypatch, account):
    monkeypatch.setattr(test_operations, "_Prov", lambda _: account)   # la usa Env.rm_factory


def test_risk_gate_approves(tmp_path, monkeypatch):
    p = Paper(tmp_path)
    use_paper_account(monkeypatch, p.account)
    out = p.env.svc.submit(proposal())
    assert out["state"] == "RISK_APPROVED", out


def test_entry_with_paper_account(tmp_path, monkeypatch):
    p = Paper(tmp_path)
    use_paper_account(monkeypatch, p.account)
    p.engine.close()
    p.ex, p.proxy.ex = p.ex2, p.ex2
    p.engine = p.build()
    oid = p.authorized()
    assert p.engine.execute_entry(oid)["state"] == "POSITION_OPEN"
    assert p.stops() and p.env.states.active_locks() == []


def test_buy_filter_check_and_filter_persistence(tmp_path):
    p = Paper(tmp_path)
    assert p.ex2.submit_market("buy", "BUY", D("0.001")).status == "FILLED"
    assert p.ex2._known_filters().step_size == D("0.00001")


@pytest.fixture
def entered(tmp_path, advancing_clock):
    """Posición abierta con el reloj quieto; avanza solo en el camino que prueba cada caso."""
    advancing_clock[0] = False
    s = Stops(tmp_path)
    oid = s.entered(take_profit_price=None)
    advancing_clock[0] = True
    return s, oid


def test_entry_and_protective_stop(tmp_path):
    s = Stops(tmp_path)
    s.entered(take_profit_price=None)
    assert len(s.stops()) == 1 and s.env.states.active_locks() == []


def test_protective_market_sell_with_zero_age_price(entered):
    s, _ = entered
    qty = s.stops()[0].quantity
    s.ex.cancel(s.stops()[0].client_order_id)
    assert s.ex.submit_market("close", "SELL", qty).status == "FILLED"


def test_stop_already_crossed_is_rejected(entered):
    s, _ = entered
    qty = s.stops()[0].quantity
    s.ex.cancel(s.stops()[0].client_order_id)
    with pytest.raises(Exception, match="de inmediato"):
        s.ex.submit_stop_loss("crossed", qty, s.market.price + 1)


def test_protection_reads_price(entered):
    s, _ = entered
    assert s.guard._price() == s.market.price


def test_take_profit_sells(entered):
    s, oid = entered
    x = ExitEngine(service=s.env.svc, exchange=s.ex, market=s.market, account_provider=s.account,
                   ledger=type("L", (), {"kind": "PAPER"})(), fx_at=lambda _: None, notify=s.notes.append)
    sold = []
    x._exit = lambda o, reason: sold.append(o) or True
    rec = s.env.store.get(oid)
    rec["record"]["proposal"]["take_profit_price"] = float(s.market.price - 1)
    x._store = type("S", (), {"get": staticmethod(lambda _: rec)})()
    assert x.evaluate_take_profit(oid) and sold == [oid]


class Market:
    def __init__(self, clock, ts_offset):
        self.clock, self.offset = clock, ts_offset

    def price_btc_usdt(self):
        return Quote(D("1"), self.clock() + self.offset)

    fx_usdt_mxn = price_btc_usdt

    def instrument_filters(self):
        return Filters(D("1"), D("1"), D("1"), self.clock() + self.offset)


@pytest.mark.parametrize("reader", [read_price, read_fx, read_filters])
@pytest.mark.parametrize("offset", [timedelta(minutes=-5, seconds=-1), timedelta(seconds=1)])
def test_stale_and_future_data_still_rejected(reader, offset):
    clock = Clock()
    with pytest.raises(DataUnavailable, match="vencido"):
        reader(Market(clock, offset), clock)


@pytest.mark.parametrize("shift", [timedelta(minutes=-5, seconds=-1), timedelta(seconds=1)])
@pytest.mark.parametrize("field", ["timestamp_utc", "fx_timestamp_utc"])
def test_risk_gate_still_rejects_stale_and_future_account(tmp_path, shift, field):
    import dataclasses
    p = Paper(tmp_path)

    class Shifted:
        def get_account_state(_):
            state = p.account.get_account_state()
            return dataclasses.replace(state, **{field: p.env.clock.now + shift})

    rm = RiskManager(account_provider=Shifted(), audit_store=p.env.audit, clock=p.env.clock, run_mode="PAPER")
    out = rm.evaluate(proposal())
    assert out["result"] != "RISK_APPROVED" and "vencido" in str(out)
