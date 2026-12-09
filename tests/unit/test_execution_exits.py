"""FEAT-034 parte A — salidas y resultado (AC-034-1, 3, 4). Todo SINTÉTICO: exchange simulado con
dobles de mercado, tipo de cambio y cuenta; sin red."""
import sys
from datetime import timedelta
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests" / "unit"))

from swingpilot.execution.exchange import OrderRejected  # noqa: E402
from swingpilot.execution.exits import ExitEngine, StrategyExitSignal  # noqa: E402
from swingpilot.execution.protection import ProtectionEngine  # noqa: E402
from swingpilot.fiscal.ledger import FiscalLedger  # noqa: E402
from swingpilot.paper.market import Quote  # noqa: E402
from swingpilot.risk.account import DataUnavailable  # noqa: E402
from test_execution_stops import Stops  # noqa: E402
from test_operations import NOW  # noqa: E402


class Exits(Stops):
    def __init__(self, tmp):
        self.ledger = FiscalLedger(tmp / "paper_ledger.db", kind="PAPER")
        self.fx_fail, self.equity = False, []
        super().__init__(tmp)
        self.x = ExitEngine(service=self.env.svc, exchange=self.ex, market=self.market,
                            account_provider=SimpleNamespace(get_account_state=self.account_state),
                            ledger=self.ledger, fx_at=self.fx_at, notify=self.notes.append)
        self.prot = ProtectionEngine(service=self.env.svc, exchange=self.proxy, market=self.market,
                                     notify=self.notes.append, on_exit_filled=self.x.on_exit_filled)
        self.x.bind(self.prot)
        self.engine._on_filled = self.prot.on_entry_filled

    def account_state(self):
        b = self.ex.balances()
        return SimpleNamespace(cash_usdt=b.usdt_free, btc_total=b.btc_total, price_btc_usdt=self.market.price,
                               fx_usdt_mxn=D("20"))

    def fx_at(self, when):
        if self.fx_fail:
            raise DataUnavailable("sin tipo de cambio")
        minute = when.replace(second=0, microsecond=0)
        if minute + timedelta(minutes=1) > self.env.clock():
            raise DataUnavailable("vela sin cerrar")
        return Quote(D("20"), minute)

    def later(self, minutes=3):
        self.env.clock.now += timedelta(minutes=minutes)

    def rows(self):
        return self.ledger.rows()


@pytest.fixture
def x(tmp_path):
    return Exits(tmp_path)


def signal(oid, **kw):
    d = dict(exit_id="e1", operation_id=oid, strategy_id="S", strategy_version="1",
             exit_reason="EXIT_CONDITION", signal_bar_close_utc=NOW, reference_price=D("55000"))
    return StrategyExitSignal(**{**d, **kw})


def test_strategy_signal_closes_with_net_pnl_and_ledger(x):
    oid = x.entered()
    x.later()
    assert x.x.on_strategy_exit_signal(signal(oid)) is True
    assert x.state(oid) == "EXIT_PENDING"        # la vela de la venta aún no cierra
    x.later()
    x.x.on_exit_filled(oid)
    assert x.state(oid) == "CLOSED" and x.stops() == []
    sells = x.sells()
    assert len(sells) == 1 and sells[0].quantity == x.qty(oid)
    rows = x.rows()
    assert [r["accion"] for r in rows] == ["BUY", "SELL"] and rows[1]["ganancia_mxn"] is not None
    assert "POSITION_OPEN" not in x.env.states.states()
    assert x.env.states.monthly_baseline_mxn()                    # AC-034-4: on_equity_update llamado


def test_signal_rejected_unknown_or_not_open(x):
    assert x.x.on_strategy_exit_signal(signal("no-existe")) is False
    oid = x.authorized()
    assert x.x.on_strategy_exit_signal(signal(oid, exit_id="e2")) is False      # AUTHORIZED
    assert x.x.on_strategy_exit_signal(signal(oid, exit_reason="OTRA")) is False
    assert x.ex.fills() == [] and len(x.notes) == 3


def test_same_exit_never_twice(x):
    oid = x.entered()
    x.later()
    assert x.x.on_strategy_exit_signal(signal(oid))
    assert not x.x.on_strategy_exit_signal(signal(oid))        # mismo exit_id
    assert not x.x.request_manual_exit(oid, "TEST")             # ya CLOSED
    assert len(x.sells()) == 1 and sum(f.quantity for f in x.sells()) == x.qty(oid)


def test_manual_exit_and_source_required(x):
    oid = x.entered()
    x.later()
    with pytest.raises(ValueError):
        x.x.request_manual_exit(oid, " ")
    assert x.x.request_manual_exit(oid, "TELEGRAM_OWNER")
    x.later()
    x.x.on_exit_filled(oid)
    assert x.state(oid) == "CLOSED"


def test_take_profit_not_configured_never_sells(tmp_path):
    x = Exits(tmp_path)
    oid = x.entered(take_profit_price=None)
    x.market.price = D("99999")
    assert x.x.evaluate_take_profit(oid) is False and x.state(oid) == "POSITION_OPEN" and x.sells() == []


def test_take_profit_leg_filled_closes(tmp_path):
    x = Exits(tmp_path)
    oid = x.entered(take_profit_price=57000)
    assert any(o.order_type == "TAKE_PROFIT" for o in x.ex.open_orders())
    x.candle("55000", "57500", "55000", "57000")
    x.later()
    x.prot.ensure_protected(oid)
    assert x.state(oid) == "CLOSED" and x.rows()[-1]["accion"] == "SELL"


def test_stop_filled_closes_with_loss_streak(x):
    oid = x.entered()
    x.candle("55000", "55000", "53000", "53500")
    x.later()
    x.prot.ensure_protected(oid)
    assert x.state(oid) == "CLOSED"
    assert x.env.states._s["loss_streak"] == 1                # pérdida neta contada


def test_ledger_unavailable_alerts_stays_pending_and_retries(x):
    oid = x.entered()
    x.fx_fail = True
    x.later()
    assert x.x.on_strategy_exit_signal(signal(oid))
    x.later()
    x.x.on_exit_filled(oid)
    assert x.state(oid) == "EXIT_PENDING" and any("Fiscal Ledger" in n for n in x.notes)
    assert "POSITION_OPEN" in x.env.states.states()           # sin cierre no se libera
    x.fx_fail = False
    x.x.on_exit_filled(oid)
    x.x.on_exit_filled(oid)                                   # repetible
    assert x.state(oid) == "CLOSED" and len(x.rows()) == 2


def test_candle_not_closed_waits(x):
    oid = x.entered()
    x.x.on_strategy_exit_signal(signal(oid))
    assert x.state(oid) == "EXIT_PENDING"
    x.later()
    x.x.on_exit_filled(oid)
    assert x.state(oid) == "CLOSED"


def test_protection_continues_during_ledger_failure(x):
    oid = x.entered()
    x.fx_fail = True
    x.x.on_strategy_exit_signal(signal(oid))
    assert x.state(oid) == "EXIT_PENDING"
    assert x.prot.ensure_protected(oid) == "EXITED"           # la protección sigue con el ledger caído
    assert len(x.sells()) == 1                                # no vendió otra vez
    assert x.state(oid) == "EXIT_PENDING" and x.rows() == []


def test_equity_unverifiable_alerts_not_blocks(x):
    oid = x.entered()
    x.later()
    x.x._account = SimpleNamespace(get_account_state=lambda: (_ for _ in ()).throw(DataUnavailable("x")))
    assert x.x.on_strategy_exit_signal(signal(oid))
    x.later()
    x.x.on_exit_filled(oid)
    assert x.state(oid) == "CLOSED"
    assert any("equity no actualizado" in n for n in x.notes)


def test_on_exit_filled_ignored_outside_exit_pending(x):
    oid = x.entered()
    x.x.on_exit_filled(oid)
    assert x.state(oid) == "POSITION_OPEN" and x.rows() == []


def test_take_profit_reached_without_exchange_order_sells_once(tmp_path):
    x = Exits(tmp_path)
    x.proxy.fail["submit_oco"] = [OrderRejected("OCO rechazada")]      # TP configurado, sin orden TP
    oid = x.entered(take_profit_price=57000)
    assert [o.order_type for o in x.ex.open_orders()] == ["STOP_LOSS"]
    x.market.price = D("56900")
    assert x.x.evaluate_take_profit(oid) is False and x.sells() == []
    x.market.price = D("57100")
    x.later()
    assert x.x.evaluate_take_profit(oid) is True
    x.later()
    x.x.on_exit_filled(oid)
    assert x.state(oid) == "CLOSED" and len(x.sells()) == 1
    assert x.x.evaluate_take_profit(oid) is False and len(x.sells()) == 1


# --------------------------------------------------------------- AC-034-2: Telegram (transporte falso)
from swingpilot.operations.service import AUTH_VALIDITY  # noqa: E402
from swingpilot.telegram import TelegramBot  # noqa: E402
from test_operations import OWNER  # noqa: E402


class FakeTg:
    def __init__(self):
        self.sent, self.disabled = [], []

    def send_message(self, chat_id, text, buttons=None):
        self.sent.append((text, buttons or []))
        return str(500 + len(self.sent))

    def disable_buttons(self, chat_id, message_id):
        self.disabled.append(message_id)


def tg_rig(tmp_path):
    x = Exits(tmp_path)
    x.tg = FakeTg()
    x.bot = TelegramBot(service=x.env.svc, transport=x.tg, owner_user_id=OWNER, chat_id=OWNER,
                        outbox_path=tmp_path / "var" / "outbox.db", exit_engine=x.x)
    return x


def msg(sender, text):
    return {"message": {"from": {"id": sender}, "chat": {"id": sender}, "text": text}}


def press(sender, data, ref):
    return {"callback_query": {"from": {"id": sender}, "data": data,
                               "message": {"message_id": ref, "chat": {"id": sender}}}}


def asked(x, oid):
    assert x.bot.handle_update(msg(OWNER, f"/exit {oid}"))["effect"] == "EXIT_CONFIRMATION"
    text, buttons = x.tg.sent[-1]
    return str(500 + len(x.tg.sent)) if False else str(500 + sum(1 for s in x.tg.sent if s[1])), buttons


def test_telegram_manual_exit_confirm_sells_once(tmp_path):
    x = tg_rig(tmp_path)
    oid = x.entered()
    ref, buttons = asked(x, oid)
    assert x.state(oid) == "POSITION_OPEN" and x.sells() == []      # pedir no vende
    assert buttons == [("Confirmar salida", f"X:{oid}")]
    assert x.bot.handle_update(press(OWNER, f"X:{oid}", ref))["effect"] == "EXIT"
    assert x.state(oid) == "EXIT_PENDING" and len(x.sells()) == 1
    assert x.bot.handle_update(press(OWNER, f"X:{oid}", ref))["effect"] == "none"     # repetida
    assert len(x.sells()) == 1
    x.later()
    x.x.on_exit_filled(oid)
    assert x.state(oid) == "CLOSED"


def test_telegram_non_owner_has_no_effect(tmp_path):
    x = tg_rig(tmp_path)
    oid = x.entered()
    assert x.bot.handle_update(msg("999", f"/exit {oid}"))["reason"] == "UNAUTHORIZED_APPROVAL_ATTEMPT"
    ref, _ = asked(x, oid)
    assert x.bot.handle_update(press("999", f"X:{oid}", ref))["reason"] == "UNAUTHORIZED_APPROVAL_ATTEMPT"
    assert x.sells() == [] and x.state(oid) == "POSITION_OPEN"
    assert x.bot.handle_update(press(OWNER, f"X:{oid}", ref))["effect"] == "EXIT"   # la confirmación seguía viva


def test_telegram_unknown_or_not_open_rejected(tmp_path):
    x = tg_rig(tmp_path)
    assert x.bot.handle_update(msg(OWNER, "/exit no-existe"))["effect"] == "none"
    oid = x.authorized()
    assert x.bot.handle_update(msg(OWNER, f"/exit {oid}"))["effect"] == "none"      # AUTHORIZED
    assert x.tg.sent and not any(s[1] for s in x.tg.sent) and x.ex.fills() == []


def test_telegram_expired_confirmation_has_no_effect(tmp_path):
    x = tg_rig(tmp_path)
    oid = x.entered()
    ref, _ = asked(x, oid)
    x.env.clock.now += AUTH_VALIDITY + timedelta(seconds=1)
    assert x.bot.handle_update(press(OWNER, f"X:{oid}", ref))["reason"] == "confirmación vencida"
    assert x.sells() == [] and x.state(oid) == "POSITION_OPEN"


def test_telegram_confirmation_of_other_message_or_state_change(tmp_path):
    x = tg_rig(tmp_path)
    oid = x.entered()
    ref, _ = asked(x, oid)
    assert x.bot.handle_update(press(OWNER, f"X:{oid}", "otro"))["effect"] == "none"
    x.x.request_manual_exit(oid, "OTRO")                      # el estado cambió tras la solicitud
    n = len(x.sells())
    assert x.bot.handle_update(press(OWNER, f"X:{oid}", ref))["effect"] == "none"
    assert len(x.sells()) == n == 1


def test_telegram_exit_unavailable_without_engine(tmp_path):
    x = tg_rig(tmp_path)
    x.bot._exit_engine = None
    oid = x.entered()
    assert x.bot.handle_update(msg(OWNER, f"/exit {oid}"))["effect"] == "none"


def test_entry_equity_callback(tmp_path):
    x = Exits(tmp_path)
    seen, real = [], x.env.states.on_equity_update
    x.env.states.on_equity_update = lambda e: (seen.append(e), real(e))[1]
    x.engine._on_equity = x.x.update_equity
    x.entered()
    b = x.ex.balances()
    assert b.btc_total > 0
    assert seen == [(b.usdt_free + b.btc_total * x.market.price) * D("20")]


def test_failed_exit_does_not_consume_exit_id(x):
    oid = x.authorized()                                         # aún no POSITION_OPEN: rechazada
    assert x.x.on_strategy_exit_signal(signal(oid)) is False and x.sells() == []
    x.engine.execute_entry(oid)
    x.later()
    assert x.x.on_strategy_exit_signal(signal(oid)) is True      # mismo exit_id: reintento válido
    assert len(x.sells()) == 1
    assert x.x.on_strategy_exit_signal(signal(oid)) is False     # ya efectiva: no repite
    assert len(x.sells()) == 1


def test_unregistered_open_is_alerted_not_silently_skipped(x):
    oid = x.entered()
    del x.env.states._s["initial_stops"][oid]                    # la apertura nunca se registró
    x.later()
    assert x.x.on_strategy_exit_signal(signal(oid))
    x.later()
    x.x.on_exit_filled(oid)
    assert x.state(oid) == "CLOSED"
    assert any("NO contada" in n for n in x.notes)
    x.x.on_exit_filled(oid)
    assert sum("NO contada" in n for n in x.notes) == 1


def test_counted_once_even_without_position_open_cause(x):
    oid = x.entered()
    x.env.states._s["causes"] = [c for c in x.env.states._s["causes"] if c != "POSITION_OPEN"]
    x.later()
    assert x.x.on_strategy_exit_signal(signal(oid))
    x.later()
    x.x.on_exit_filled(oid)
    assert x.env.states.monthly_trade_count() == 1 and x.state(oid) == "CLOSED"


def test_foreign_order_fills_never_enter_ledger(x):
    oid = x.entered()
    x.later()
    assert x.x.on_strategy_exit_signal(signal(oid))
    x.later()
    cid = x.env.store.exit_intents(oid)[-1]["client_order_id"]
    real = x.ex.get_order
    x.ex.get_order = lambda c: _foreign(real(c), c == cid)
    x.x.on_exit_filled(oid)
    assert x.state(oid) == "EXIT_PENDING" and "SELL" not in [r["accion"] for r in x.rows()]
    assert any("no coincide" in n for n in x.notes)
    assert x.env.states.monthly_trade_count() == 0


def _foreign(order, is_target):
    if not is_target or order is None:
        return order
    import dataclasses
    return dataclasses.replace(order, quantity=order.quantity + 1)


def test_confirm_exit_with_foreign_ref_does_not_disable_other_buttons(tmp_path):
    x = tg_rig(tmp_path)
    oid = x.entered()
    ref, _ = asked(x, oid)
    x.tg.disabled.clear()
    assert x.bot.handle_update(press(OWNER, f"X:{oid}", "ajeno-777"))["effect"] == "none"
    assert x.tg.disabled == []                                   # no toca botones de otros mensajes
    assert x.bot.handle_update(press(OWNER, "X:otra-op", ref))["effect"] == "none"
    assert x.tg.disabled == []
    assert x.bot.handle_update(press(OWNER, f"X:{oid}", ref))["effect"] == "EXIT"
    assert x.tg.disabled == [ref]


# --------------------------------------------------------------- TC-STOP-010 (SINTÉTICO, exchange simulado)
def test_tc_stop_010_tp_leg_fills_cancels_stop_leg(tmp_path):
    x = Exits(tmp_path)
    oid = x.entered(take_profit_price=57000)
    assert sorted(o.order_type for o in x.ex.open_orders()) == ["STOP_LOSS", "TAKE_PROFIT"]
    x.candle("55000", "57500", "55000", "57000")
    assert x.ex.open_orders() == [] and x.ex.balances().btc_total == 0
    types = {o.order_type: o.status for o in map(x.ex.get_order, [i["client_order_id"] for i in x.env.store.exit_intents(oid)])}
    assert types["TAKE_PROFIT"] == "FILLED" and types["STOP_LOSS"] in ("CANCELLED", "CANCELED")
    x.later()
    x.prot.ensure_protected(oid)
    assert x.state(oid) == "CLOSED" and len(x.sells()) == 1 and x.ex.open_orders() == []
    assert x.env.states._s["loss_streak"] == 0


def test_tc_stop_010_stop_leg_fills_cancels_tp_leg(tmp_path):
    x = Exits(tmp_path)
    oid = x.entered(take_profit_price=57000)
    x.candle("55000", "55100", "53500", "53600")
    assert x.ex.open_orders() == [] and x.ex.balances().btc_total == 0
    types = {o.order_type: o.status for o in map(x.ex.get_order, [i["client_order_id"] for i in x.env.store.exit_intents(oid)])}
    assert types["STOP_LOSS"] == "FILLED" and types["TAKE_PROFIT"] in ("CANCELLED", "CANCELED")
    x.later()
    x.prot.ensure_protected(oid)
    assert x.state(oid) == "CLOSED" and len(x.sells()) == 1 and x.env.states._s["loss_streak"] == 1
