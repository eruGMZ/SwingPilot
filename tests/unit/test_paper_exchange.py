"""FEAT-029: exchange simulado y cuenta de Paper (AC-029-1..7). Solo fakes, sin red."""
import ast
import sqlite3
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from pathlib import Path

import pytest

from swingpilot.audit.event_store import RiskAuditStore
from swingpilot.execution.exchange import DuplicateClientOrderId, OrderRejected
from swingpilot.paper.account import (INIT_CORRELATION_ID, PaperAccountProvider,
                                      build_paper_risk_manager, initialize_paper_account)
from swingpilot.paper.exchange import PartialFillForbidden, SimulatedExchange
from swingpilot.paper.market import Candle, Filters, Quote
from swingpilot.risk.account import DataUnavailable
from swingpilot.risk.manager import RiskConfig, effective_fee_rate
from swingpilot.security.startup import MODES

T0 = datetime(2026, 12, 8, 12, 0, 30, tzinfo=timezone.utc)
FEE = D("0.001")


class Clock:
    now = T0

    def __call__(self):
        return self.now


class Market:
    def __init__(self, clock):
        self.clock = clock
        self.price, self.fx = D("50000"), D("20")
        self.step, self.min_qty, self.min_notional = D("0.00001"), D("0.00001"), D("5")
        self.age = {"price": timedelta(0), "fx": timedelta(0), "filters": timedelta(0)}

    def price_btc_usdt(self):
        return None if self.price is None else Quote(self.price, self.clock() - self.age["price"])

    def fx_usdt_mxn(self):
        return None if self.fx is None else Quote(self.fx, self.clock() - self.age["fx"])

    def instrument_filters(self):
        return Filters(self.step, self.min_qty, self.min_notional, self.clock() - self.age["filters"])


class Env:
    def __init__(self, tmp_path, *, init=True, **kw):
        self.path = tmp_path / "sim_exchange.db"
        self.clock = Clock()
        self.market = Market(self.clock)
        self.audit = RiskAuditStore(tmp_path / "audit.db")
        kw.setdefault("run_mode", None)
        self.ex = SimulatedExchange(self.path, market=self.market, clock=self.clock, **kw)
        if init:  # 3000 MXN / 20 = 150 USDT
            initialize_paper_account(self.ex, self.market, self.audit, self.clock)

    def buy(self, qty="0.002", cid="buy-1"):
        return self.ex.submit_market(cid, "BUY", D(qty))

    def oco(self, qty="0.002", stop="49000", tp="52000", sid="stop", tid="tp"):
        return self.ex.submit_oco(stop_client_order_id=sid, take_profit_client_order_id=tid,
                                  quantity=D(qty), stop_price=D(stop), take_profit_price=D(tp))

    def candle(self, minutes, o, h, low, c):
        open_utc = T0.replace(second=0) + timedelta(minutes=minutes)
        self.clock.now = max(self.clock.now, open_utc + timedelta(minutes=1))
        return Candle(open_utc, D(o), D(h), D(low), D(c))


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


def snapshot(ex):
    b = ex.balances()
    return b.usdt_free, b.btc_free, b.btc_locked, len(ex.fills()), len(ex.open_orders())


# ---------------------------------------------------------------- AC-029-1
def test_repeated_client_id_never_creates_a_second_order(env):
    first = env.buy()
    env.market.price = None  # el reenvío no necesita precio
    assert env.buy() == first
    with pytest.raises(DuplicateClientOrderId):
        env.buy("0.001")
    with pytest.raises(DuplicateClientOrderId):
        env.ex.submit_stop_loss("buy-1", D("0.002"), D("49000"))
    assert len(env.ex.fills()) == 1


def test_repeated_oco_is_idempotent_and_ids_cannot_be_mixed(env):
    env.buy()
    legs = env.oco()
    assert env.oco() == legs
    assert env.ex.balances().btc_locked == D("0.002")
    for kw in ({"sid": "stop", "tid": "other"}, {"sid": "x", "tid": "x"}, {"stop": "48000"}):
        with pytest.raises(DuplicateClientOrderId):
            env.oco(**kw)
    assert len(env.ex.open_orders()) == 2


def test_client_id_length(env):
    for cid in ("", "x" * 37, None):
        with pytest.raises(OrderRejected):
            env.ex.submit_market(cid, "BUY", D("0.001"))
    assert env.ex.submit_market("x" * 36, "BUY", D("0.001")).status == "FILLED"


def test_state_is_durable_and_fills_are_append_only(env):
    env.buy()
    env.oco()
    before = snapshot(env.ex), env.ex.get_order("stop")
    env.ex.close()
    again = SimulatedExchange(env.path, market=env.market, run_mode="PAPER", clock=env.clock)
    assert (snapshot(again), again.get_order("stop")) == before
    assert again.get_order("missing") is None
    db = sqlite3.connect(env.path)
    for sql in ("UPDATE fills SET price='1'", "DELETE FROM fills"):
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(sql)


def test_order_balances_and_fill_are_atomic(env, tmp_path):
    db = sqlite3.connect(env.path)
    db.execute("CREATE TRIGGER boom BEFORE INSERT ON fills BEGIN SELECT RAISE(ABORT,'boom'); END")
    db.commit()
    before = snapshot(env.ex)
    with pytest.raises(sqlite3.IntegrityError):
        env.buy()
    assert snapshot(env.ex) == before and env.ex.get_order("buy-1") is None


def test_store_is_never_state_db(tmp_path):
    with pytest.raises(ValueError):
        SimulatedExchange(tmp_path / "state.db", market=Market(Clock()), run_mode="PAPER")


# ---------------------------------------------------------------- AC-029-2
def test_insufficient_cash_or_free_btc_is_rejected(env):
    before = snapshot(env.ex)
    with pytest.raises(OrderRejected, match="efectivo"):
        env.buy("0.003")  # 150.15 + comisión > 150
    with pytest.raises(OrderRejected, match="BTC libre"):
        env.ex.submit_market("s", "SELL", D("0.001"))
    assert snapshot(env.ex) == before


def test_locked_btc_cannot_be_sold_twice(env):
    env.buy()
    env.ex.submit_stop_loss("stop-1", D("0.002"), D("49000"))
    with pytest.raises(OrderRejected):
        env.ex.submit_market("s", "SELL", D("0.001"))
    with pytest.raises(OrderRejected):
        env.ex.submit_stop_loss("stop-2", D("0.001"), D("48000"))
    with pytest.raises(OrderRejected):
        env.oco(qty="0.001")
    env.ex.cancel("stop-1")
    assert env.ex.balances().btc_free == D("0.002")
    assert env.ex.submit_market("s", "SELL", D("0.002")).status == "FILLED"
    with pytest.raises(OrderRejected):
        env.ex.cancel("stop-1")


def test_cancelling_one_oco_leg_cancels_both(env):
    env.buy()
    env.oco()
    env.ex.cancel("tp")
    assert env.ex.get_order("stop").status == "CANCELED"
    assert env.ex.balances().btc_free == D("0.002") and env.ex.balances().btc_locked == 0


@pytest.mark.parametrize("qty,setup,match", [
    ("0.000015", {}, "stepSize"),
    ("0.00005", {"min_qty": D("0.0001")}, "minQty"),
    ("0.00005", {}, "minNotional"),
])
def test_instrument_filters(env, qty, setup, match):
    for k, v in setup.items():
        setattr(env.market, k, v)
    with pytest.raises(OrderRejected, match=match):
        env.buy(qty)
    assert env.ex.fills() == []


@pytest.mark.parametrize("qty", [D("0"), D("-1"), D("NaN"), 0.001, None])
def test_invalid_quantity(env, qty):
    with pytest.raises(OrderRejected):
        env.ex.submit_market("b", "BUY", qty)


# ---------------------------------------------------------------- AC-029-3 y 4
def test_market_fills_with_adverse_slippage_and_sizing_fee(env):
    env.buy()
    env.ex.submit_market("sell-1", "SELL", D("0.002"))
    buy, sell = env.ex.fills()
    assert (buy.price, sell.price) == (D("50050"), D("49950"))
    assert effective_fee_rate(None, RiskConfig()) == FEE
    assert buy.fee_usdt == D("0.002") * D("50050") * FEE
    assert sell.fee_usdt == D("0.002") * D("49950") * FEE
    assert env.ex.balances().usdt_free == (
        D("150") - D("100.1") - buy.fee_usdt + D("99.9") - sell.fee_usdt)


def test_simulator_fee_follows_the_sizing_configuration(tmp_path):
    env = Env(tmp_path, config=RiskConfig(fee_floor=D("0.002")))
    env.buy()
    assert env.ex.fills()[0].fee_usdt == D("100.1") * D("0.002")


@pytest.mark.parametrize("candle,leg,base", [
    (("49500", "49600", "48900", "49000"), "stop", "49000"),   # toque
    (("48000", "48100", "47900", "48000"), "stop", "48000"),   # hueco bajista
    (("51000", "52100", "50900", "52000"), "tp", "52000"),     # toque
    (("53000", "53100", "52900", "53000"), "tp", "53000"),     # hueco alcista
    (("50000", "53000", "48000", "50000"), "stop", "49000"),   # toca ambos
    (("53000", "53100", "48000", "50000"), "stop", "49000"),   # ambos con hueco alcista
])
def test_stop_and_take_profit_on_candles(env, candle, leg, base):
    env.buy()
    env.oco()
    c = env.candle(1, *candle)
    [fill] = env.ex.process_candle(c)
    assert (fill.client_order_id, fill.price) == (leg, D(base) * D("0.999"))
    assert fill.fee_usdt == fill.quantity * fill.price * FEE
    assert env.ex.get_order("tp" if leg == "stop" else "stop").status == "CANCELED"
    assert env.ex.balances().btc_total == 0
    assert env.ex.process_candle(c) == [] and len(env.ex.fills()) == 2


def test_placement_candle_fills_at_level_and_earlier_candles_are_ignored(env):
    env.buy()
    env.oco()
    assert env.ex.process_candle(env.candle(-1, "48000", "48000", "47000", "47500")) == []
    [fill] = env.ex.process_candle(env.candle(0, "48000", "50000", "47000", "49500"))
    assert fill.price == D("49000") * D("0.999")


def test_untouched_candle_does_not_fill(env):
    env.buy()
    env.oco()
    assert env.ex.process_candle(env.candle(1, "50000", "51999", "49001", "50000")) == []
    assert len(env.ex.open_orders()) == 2


@pytest.mark.parametrize("name,value", [("price", None), ("price", D("0")), ("price", D("NaN")),
                                        ("price", D("Infinity")), ("price", 50000.0),
                                        ("step", D("0")), ("min_notional", D("-1"))])
def test_no_fill_without_verifiable_data(env, name, value):
    setattr(env.market, name, value)
    before = snapshot(env.ex)
    with pytest.raises(DataUnavailable):
        env.buy()
    assert snapshot(env.ex) == before


@pytest.mark.parametrize("what", ["price", "filters"])
@pytest.mark.parametrize("age", [timedelta(minutes=5, seconds=1), timedelta(seconds=-1)])
def test_no_fill_with_stale_or_future_data(env, what, age):
    env.market.age[what] = age
    with pytest.raises(DataUnavailable):
        env.buy()
    assert env.ex.fills() == []


def test_invalid_candle_is_rejected(env):
    env.buy()
    env.oco()
    good = env.candle(1, "50000", "50000", "48000", "49000")
    for bad in (None, Candle(good.open_utc, D("NaN"), good.high, good.low, good.close),
                Candle(good.open_utc, good.open, D("1"), good.low, good.close),
                Candle(good.open_utc + timedelta(hours=1), good.open, good.high, good.low, good.close)):
        with pytest.raises(DataUnavailable):
            env.ex.process_candle(bad)
    assert len(env.ex.fills()) == 1


# ---------------------------------------------------------------- protección ya cruzada
@pytest.mark.parametrize("stop", ["50000", "50001"])
def test_stop_at_or_above_market_is_rejected(env, stop):
    env.buy()
    before = snapshot(env.ex)
    with pytest.raises(OrderRejected, match="inmediato"):
        env.ex.submit_stop_loss("s", D("0.002"), D(stop))
    with pytest.raises(OrderRejected, match="inmediato"):
        env.oco(stop=stop)
    assert snapshot(env.ex) == before


@pytest.mark.parametrize("tp", ["50000", "49999"])
def test_take_profit_at_or_below_market_is_rejected(env, tp):
    env.buy()
    with pytest.raises(OrderRejected, match="inmediato"):
        env.oco(tp=tp)
    assert env.ex.open_orders() == []


@pytest.mark.parametrize("price,age", [(None, 0), (D("48000"), 301)])
def test_protection_is_accepted_without_a_fresh_price(env, price, age):
    env.buy()
    env.market.price = price
    env.market.age["price"] = timedelta(seconds=age)
    assert env.ex.submit_stop_loss("s", D("0.001"), D("49000")).status == "NEW"
    assert len(env.oco(qty="0.001")) == 2


def test_placement_candle_stop_never_fills_above_the_high(env):
    env.buy()
    env.market.price = None
    env.ex.submit_stop_loss("s", D("0.002"), D("49000"))
    [fill] = env.ex.process_candle(env.candle(0, "48000", "48500", "47000", "47500"))
    assert fill.price == D("48500") * D("0.999")


# ---------------------------------------------------------------- orden y cierre de velas
def test_candle_older_than_the_watermark_never_fills(env):
    env.buy()
    env.oco()
    earlier = env.candle(1, "50000", "50000", "48000", "49000")
    assert env.ex.process_candle(env.candle(2, "50000", "50100", "49900", "50000")) == []
    assert env.ex.process_candle(earlier) == []
    assert len(env.ex.open_orders()) == 2


def test_unfinished_candle_has_no_effect(env):
    env.buy()
    env.oco()
    candle = Candle(T0.replace(second=0), D("50000"), D("50000"), D("48000"), D("49000"))
    with pytest.raises(DataUnavailable, match="sin cerrar"):
        env.ex.process_candle(candle)
    assert len(env.ex.open_orders()) == 2
    env.clock.now = candle.open_utc + timedelta(minutes=1)  # al cerrar sí se procesa
    assert len(env.ex.process_candle(candle)) == 1


def test_watermark_survives_reopening_the_store(env):
    env.buy()
    env.oco()
    earlier = env.candle(1, "50000", "50000", "48000", "49000")
    env.ex.process_candle(env.candle(2, "50000", "50100", "49900", "50000"))
    env.ex.close()
    again = SimulatedExchange(env.path, market=env.market, run_mode="PAPER", clock=env.clock)
    assert again.process_candle(earlier) == []
    assert len(again.open_orders()) == 2


# ---------------------------------------------------------------- filtros de las ventas
def _no_filters():
    raise ConnectionError("sin filtros")


@pytest.mark.parametrize("outage", ["stale", "absent"])
def test_sells_use_last_known_filters_but_buys_need_fresh_ones(env, outage):
    env.buy()
    env.ex.close()
    env.ex = SimulatedExchange(env.path, market=env.market, run_mode=None, clock=env.clock)
    if outage == "stale":
        env.market.age["filters"] = timedelta(days=30)
    else:
        env.market.instrument_filters = _no_filters
    with pytest.raises(DataUnavailable):
        env.buy("0.0005", "buy-2")
    with pytest.raises(OrderRejected, match="stepSize"):
        env.ex.submit_stop_loss("bad", D("0.000015"), D("49000"))
    assert env.ex.submit_stop_loss("s", D("0.0005"), D("49000")).status == "NEW"
    assert len(env.oco(qty="0.0005")) == 2
    assert env.ex.submit_market("m", "SELL", D("0.0005")).status == "FILLED"


def test_sells_are_rejected_if_filters_were_never_known(env):
    env.market.instrument_filters = _no_filters
    for submit in (lambda: env.ex.submit_stop_loss("s", D("0.001"), D("49000")),
                   lambda: env.oco(),
                   lambda: env.ex.submit_market("m", "SELL", D("0.001"))):
        with pytest.raises(OrderRejected, match="nunca conocidos"):
            submit()
    assert env.ex.open_orders() == []


# ---------------------------------------------------------------- configuración compartida
def test_paper_risk_manager_cannot_drift_from_the_exchange_config(tmp_path):
    cfg = RiskConfig(fee_floor=D("0.002"))
    env = Env(tmp_path, config=cfg)
    rm = build_paper_risk_manager(env.ex, env.market, env.audit, clock=env.clock)
    assert rm._cfg == cfg
    with pytest.raises(ValueError, match="difiere"):
        build_paper_risk_manager(env.ex, env.market, env.audit, config=RiskConfig())


# ---------------------------------------------------------------- AC-029-5
def test_initial_capital_is_converted_once_and_audited(env):
    assert env.ex.balances().usdt_free == D("150")
    env.market.fx = D("10")
    initialize_paper_account(env.ex, env.market, env.audit, env.clock)
    assert env.ex.balances().usdt_free == D("150")
    [event] = env.audit.by_correlation(INIT_CORRELATION_ID)
    assert event["inputs"]["fx_usdt_mxn"] == "20" and event["account_source"] == "PAPER_LEDGER"
    assert D(event["result"]["initial_capital_usdt"]) == D("150")
    assert (event["component"], event["actor"]) == ("RISK_MANAGER", "PAPER_ACCOUNT")


@pytest.mark.parametrize("fx,age", [(None, 0), (D("0"), 0), (D("NaN"), 0), (D("20"), 301)])
def test_without_fx_the_account_is_not_initialized(tmp_path, fx, age):
    env = Env(tmp_path, init=False)
    env.market.fx = fx
    env.market.age["fx"] = timedelta(seconds=age)
    with pytest.raises(DataUnavailable):
        initialize_paper_account(env.ex, env.market, env.audit, env.clock)
    assert env.ex.initial_record() is None and env.audit.count() == 0
    with pytest.raises(DataUnavailable):
        env.ex.balances()


def test_failed_audit_blocks_the_account_until_published(tmp_path):
    env = Env(tmp_path, init=False)

    class Broken:
        def by_correlation(self, _):
            return []

        def append(self, _):
            raise OSError("disco lleno")

    with pytest.raises(OSError):
        initialize_paper_account(env.ex, env.market, Broken(), env.clock)
    provider = PaperAccountProvider(env.ex, env.market, env.audit, env.clock)
    with pytest.raises(DataUnavailable):
        provider.get_account_state()
    env.market.fx = D("10")  # reintento: se publica la conversión original
    initialize_paper_account(env.ex, env.market, env.audit, env.clock)
    assert env.audit.count() == 1 and provider.get_account_state().cash_usdt == D("150")


# ---------------------------------------------------------------- AC-029-6
def test_account_state_counts_free_plus_locked_btc(env):
    env.buy()
    env.ex.submit_stop_loss("s", D("0.001"), D("49000"))
    st = PaperAccountProvider(env.ex, env.market, env.audit, env.clock).get_account_state()
    assert st.account_source == "PAPER_LEDGER" and st.fee_rate is None
    assert st.btc_total == D("0.002") and st.cash_usdt == env.ex.balances().usdt_free
    assert (st.price_btc_usdt, st.fx_usdt_mxn, st.timestamp_utc) == (D("50000"), D("20"), T0)


@pytest.mark.parametrize("what", ["price", "fx", "filters"])
def test_account_state_unavailable_with_stale_data(env, what):
    env.market.age[what] = timedelta(minutes=6)
    with pytest.raises(DataUnavailable):
        PaperAccountProvider(env.ex, env.market, env.audit, env.clock).get_account_state()


def test_account_state_unavailable_when_port_fails(env):
    def fail():
        raise ConnectionError("sin datos")

    env.market.price_btc_usdt = fail
    with pytest.raises(DataUnavailable):
        PaperAccountProvider(env.ex, env.market, env.audit, env.clock).get_account_state()


def test_paper_risk_manager_has_run_mode_audit_and_source(env):
    rm = build_paper_risk_manager(env.ex, env.market, env.audit, clock=env.clock)
    assert rm._mode == "PAPER" and rm._audit is env.audit
    assert rm._account.account_source == "PAPER_LEDGER"
    with pytest.raises(ValueError):
        build_paper_risk_manager(env.ex, env.market, None)


# ---------------------------------------------------------------- AC-029-7
@pytest.mark.parametrize("mode", MODES)
def test_partial_fills_are_not_selectable_in_any_run_mode(tmp_path, mode):
    with pytest.raises((PartialFillForbidden, ValueError)):
        SimulatedExchange(tmp_path / "x.db", market=Market(Clock()), run_mode=mode,
                          test_fill_policy=lambda o: D("0"))


@pytest.mark.parametrize("mode", ["RESEARCH", "LIVE", "paper"])
def test_simulator_only_runs_in_paper(tmp_path, mode):
    with pytest.raises(ValueError):
        SimulatedExchange(tmp_path / "x.db", market=Market(Clock()), run_mode=mode)


def test_injected_partial_fills(tmp_path):
    env = Env(tmp_path, test_fill_policy=lambda o: min(D("0.001"), o.quantity - o.filled_quantity))
    assert env.buy().status == "PARTIALLY_FILLED"
    env.ex.cancel("buy-1")
    assert env.ex.balances().btc_free == D("0.001")
    env.buy("0.001", "buy-2")
    env.oco()
    env.ex.process_candle(env.candle(1, "50000", "50000", "48900", "49000"))
    assert env.ex.get_order("stop").status == "PARTIALLY_FILLED"
    assert env.ex.get_order("tp").status == "CANCELED"
    assert env.ex.balances().btc_locked == D("0.001")
    env.ex.process_candle(env.candle(2, "48000", "48100", "47900", "48000"))
    assert env.ex.get_order("stop").status == "FILLED" and env.ex.balances().btc_total == 0


def test_static_scan_no_network_credentials_or_private_client():
    root = Path(__file__).resolve().parents[2] / "src" / "swingpilot"
    forbidden = ("socket", "ssl", "http", "urllib", "requests", "httpx", "aiohttp", "websocket",
                 "websockets", "binance", "ccxt", "subprocess", "os",
                 "swingpilot.security.credentials", "swingpilot.market_data", "swingpilot.telegram")
    files = [*root.joinpath("paper").glob("*.py"), *root.joinpath("execution").glob("*.py")]
    assert len(files) >= 6
    for path in files:
        text = path.read_text()
        for node in ast.walk(ast.parse(text)):
            names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                     else [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
            for n in names:
                assert not any(n == f or n.startswith(f + ".") for f in forbidden), (path, n)
        for token in ("api_key", "apikey", "api_secret", "https://", "wss://", "__import__"):
            assert token not in text.lower(), (path, token)
