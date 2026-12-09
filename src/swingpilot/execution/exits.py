"""Salidas y resultado de la operación (FEAT-034; REQ-G-020..025; data_flow.md §2; DEC-044 Q66).

Toda venta pasa por `ProtectionEngine.sell_position` (intención persistida + `_send`). `on_exit_filled`
es el gancho de FEAT-033: repetible y válido en EXIT_PENDING; decide CLOSED. Fail-Closed: sin ledger
completo, sin ejecuciones coherentes o sin cuenta verificable no se cierra ni se inventa un valor.
Los fallos del ledger / equity avisan (visible) y nunca bloquean acciones de protección.
Solo PAPER. La instrucción manual llega por `request_manual_exit`; Telegram es la PARTE B.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Callable

from swingpilot.execution.protection import CLOSE_SUBMITTED, EXITED, MANUAL_EXIT_PREFIX
from swingpilot.fiscal.ledger import FiscalLedger, LedgerError, UnsupportedFills, operation_time
from swingpilot.risk.account import DataUnavailable

_log = logging.getLogger(__name__)
EXIT_REASONS = ("EXIT_CONDITION", "INVALIDATION", "TIME_EXIT")


@dataclass(frozen=True)
class StrategyExitSignal:
    """STRATEGY_EXIT_SIGNAL (api_contracts.md §3.8 B.5), campos que usa la ejecución."""
    exit_id: str
    operation_id: str
    strategy_id: str
    strategy_version: str
    exit_reason: str
    signal_bar_close_utc: datetime
    reference_price: Decimal


class ExitEngine:
    def __init__(self, *, service, exchange, market, account_provider, ledger: FiscalLedger,
                 fx_at: Callable[[datetime], object], notify: Callable[[str], None]):
        if service.run_mode != "PAPER" or ledger.kind != "PAPER":
            raise ValueError("IMPL-5 solo registra salidas simuladas")
        if not callable(notify) or not callable(fx_at):
            raise ValueError("notify y fx_at obligatorios")
        self._svc, self._store, self._states = service, service.store, service.risk_states
        self._exchange, self._market, self._account = exchange, market, account_provider
        self._ledger, self._fx_at, self._notify = ledger, fx_at, notify
        self._protection = None
        self._seen: set[str] = set()
        self._counted: set[str] = set()      # operaciones ya contadas (una repetición no cuenta dos veces)

    def bind(self, protection) -> None:
        """`ProtectionEngine` se crea con `on_exit_filled=self.on_exit_filled` y se liga aquí."""
        self._protection = protection

    # ------------------------------------------------------------------ salidas voluntarias
    def on_strategy_exit_signal(self, signal: StrategyExitSignal) -> bool:
        """Autónoma (DEC-011): sin autorización humana. Operación desconocida o fuera de
        POSITION_OPEN → rechazo con aviso, sin venta. Un `exit_id` actúa una sola vez."""
        if (not isinstance(signal, StrategyExitSignal) or signal.exit_reason not in EXIT_REASONS
                or not isinstance(signal.reference_price, Decimal) or not signal.reference_price.is_finite()
                or signal.reference_price <= 0 or not signal.exit_id):
            self._alert(getattr(signal, "operation_id", None), "señal de salida mal formada: rechazada")
            return False
        if signal.exit_id in self._seen:
            self._alert(signal.operation_id, f"señal {signal.exit_id} repetida: sin efecto")
            return False
        done = self._exit(signal.operation_id,
                          f"salida {signal.exit_reason} ({signal.strategy_id} {signal.strategy_version}, "
                          f"señal {signal.exit_id})")
        if done:                      # solo una salida efectiva consume el exit_id; un fallo se puede reintentar
            self._seen.add(signal.exit_id)
        return done

    def request_manual_exit(self, operation_id: str, source: str) -> bool:
        """Instrucción manual; quien llama (PARTE B) ya verificó propietario y confirmación."""
        if not isinstance(source, str) or not source.strip():
            raise ValueError("origen de la instrucción manual obligatorio")
        return self._exit(operation_id, f"{MANUAL_EXIT_PREFIX} ({source})")

    def evaluate_take_profit(self, operation_id: str) -> bool:
        """Take-profit configurado y alcanzado sin orden que lo ejecute en el exchange."""
        op = self._store.get(operation_id)
        target = None if op is None else op["record"]["proposal"].get("take_profit_price")
        if op is None or op["state"] != "POSITION_OPEN" or target is None:
            return False
        try:
            from swingpilot.paper.market import read_price
            price = read_price(self._market, self._svc._clock()).value
        except Exception as exc:
            self._alert(operation_id, f"take-profit no evaluable: {type(exc).__name__}")
            return False
        return price >= Decimal(str(target)) and self._exit(operation_id, f"salida take-profit {target}")

    def _exit(self, operation_id: str, reason: str) -> bool:
        op = self._store.get(operation_id) if isinstance(operation_id, str) else None
        if op is None or op["state"] != "POSITION_OPEN" or self._protection is None:
            self._alert(operation_id, f"salida rechazada: operación {op and op['state']}; no se vende")
            return False
        result = self._protection.sell_position(operation_id, reason)
        if result not in (EXITED, CLOSE_SUBMITTED):
            self._alert(operation_id, f"salida no completada ({result})")
            return False
        return True

    # ------------------------------------------------------------------ resultado
    def on_exit_filled(self, operation_id: str) -> None:
        """Repetible (EXIT_PENDING). Registra en el ledger, calcula el PnL neto, cuenta la
        operación y la pasa a CLOSED solo con todo registrado."""
        op = self._store.get(operation_id)
        if op is None or op["state"] != "EXIT_PENDING":
            return
        try:
            buys, sells = self._executions(operation_id)
            bought, sold = sum(f.quantity for _, f in buys), sum(f.quantity for _, f in sells)
            if sold != bought or bought <= 0:
                raise LedgerError(f"vendido {sold} distinto de lo comprado {bought}")
            if not self._record(operation_id, buys + sells):
                return
            pnl = (sum(f.quantity * f.price for _, f in sells) - sum(f.quantity * f.price for _, f in buys)
                   - sum(f.fee_usdt for _, f in buys + sells))
        except Exception as exc:
            self._alert(operation_id, f"resultado de la salida no registrado ({type(exc).__name__}: {exc}); "
                                      "sigue EXIT_PENDING")
            return
        if operation_id not in self._counted:
            try:
                self._states.on_position_closed(operation_id, pnl)
                self._counted.add(operation_id)
            except Exception as exc:       # apertura nunca registrada u otro fallo: nunca silencioso
                self._counted.add(operation_id)
                self._alert(operation_id, f"operación cerrada NO contada en el riesgo ({type(exc).__name__}: "
                                          f"{exc}); revisión manual")
        self._svc.transition(operation_id, "CLOSED", f"PnL neto {pnl} USDT")
        self.update_equity()

    def _executions(self, operation_id: str) -> tuple[list, list]:
        buys, sells = [], []
        for intent in self._store.order_intents(operation_id):
            buys += self._pairs(intent, "BUY")
        for intent in self._store.exit_intents(operation_id):
            sells += self._pairs(intent, "SELL")
        return buys, sells

    def _pairs(self, intent: dict, side: str) -> list:
        cid = intent["client_order_id"]
        order = self._exchange.get_order(cid)
        if order is not None and not (order.side == intent["side"] and order.order_type == intent["order_type"]
                                      and order.quantity == Decimal(str(intent["quantity"]))
                                      and ("level_price" not in intent or order.level_price == (
                                          None if intent["level_price"] is None else Decimal(str(intent["level_price"]))))):
            self._states.activate_exchange_desync(f"orden ajena con id {cid}")
            raise LedgerError(f"orden {cid} no coincide con la intención: no entra al ledger")
        fills = [f for f in self._exchange.fills(cid) if f.side == side] if order else []
        return [(order, f) for f in fills]

    def _record(self, operation_id: str, pairs: list) -> bool:
        """Orden de ejecución; True si todo quedó registrado. Avisa y devuelve False si no."""
        by_order: dict[str, list] = {}
        for order, fill in pairs:
            by_order.setdefault(order.client_order_id, [order, []])[1].append(fill)
        ordered = sorted(by_order.values(), key=lambda p: min((operation_time(p[0], f), f.fill_id) for f in p[1]))
        for order, fills in ordered:
            try:
                now = self._svc._clock()
                try:
                    self._ledger.record_fill(order, fills, None, now=now)   # ya registrada: sin tipo de cambio
                except DataUnavailable:
                    when = operation_time(order, fills[0])
                    self._ledger.record_fill(order, fills, self._fx_at(when), now=now)
            except (DataUnavailable, UnsupportedFills, LedgerError) as exc:
                self._alert(operation_id, f"Fiscal Ledger: {order.client_order_id} sin registrar "
                                          f"({type(exc).__name__}: {exc}); se reintenta")
                return False
        return True

    # ------------------------------------------------------------------ equity
    def update_equity(self) -> Decimal | None:
        """`on_equity_update` con el equity en MXN de la cuenta verificada; sin cuenta no hay valor."""
        try:
            a = self._account.get_account_state()
            equity = (a.cash_usdt + a.btc_total * a.price_btc_usdt) * a.fx_usdt_mxn
            return self._states.on_equity_update(equity)
        except Exception as exc:
            self._alert(None, f"equity no actualizado ({type(exc).__name__}): {exc}")
            return None

    def _alert(self, operation_id, text: str) -> None:
        try:
            self._notify(f"Operación {operation_id}: {text}" if operation_id else text)
        except Exception as exc:
            _log.error("aviso fallido (%s)", type(exc).__name__)
