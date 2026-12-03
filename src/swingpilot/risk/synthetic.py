"""Contrato de eventos sintéticos de IMPL-4 para TC-RM SINTÉTICO (FEAT-025, AC-025-3;
IMPL-4_plan §7). Misma forma que emitirá IMPL-5: ORDER_FILLED (→ ORDER_EXECUTION),
POSITION_CLOSE con PnL neto tras comisiones (→ POSITION_CLOSE y, si hay pérdida,
REALIZED_LOSS) y actualización a mercado (MARKET_UPDATE → EQUITY_UPDATE). IMPL-5 solo
sustituye la fuente; obligación de re-ejecución registrada en la matriz TC-RM.

`SyntheticLedger` aplica los eventos a una cuenta virtual en Decimal y produce el
`AccountState` resultante con account_source=FIXTURE (nunca seleccionable en un modo).
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal

from swingpilot.risk.account import AccountState
from swingpilot.risk.audit import make_event

SYNTHETIC_ACTOR = "SYNTHETIC_IMPL4"


@dataclass(frozen=True)
class OrderFilled:          # forma de ORDER_FILLED (§2): compra ejecutada
    operation_id: str
    quantity: Decimal
    price: Decimal
    fee_usdt: Decimal


@dataclass(frozen=True)
class PositionClose:        # forma de POSITION_CLOSE con PnL neto tras comisiones
    operation_id: str
    quantity: Decimal
    price: Decimal
    fee_usdt: Decimal


@dataclass(frozen=True)
class MarketUpdate:         # actualización a mercado
    price: Decimal
    timestamp_utc: datetime


class SyntheticLedger:
    def __init__(self, state: AccountState, correlation_id: str):
        if state.account_source != "FIXTURE":
            raise ValueError("el libro sintético solo opera con account_source=FIXTURE")
        self.state = state
        self.cid = correlation_id
        self.entry_cost: Decimal = Decimal("0")   # coste de entrada incl. comisión
        self.events: list[dict] = []
        self.realized_pnl: list[Decimal] = []

    def _ev(self, et, inputs, formula, result, operation_id=None, **kw):
        cause = self.events[-1]["audit_event_id"] if self.events else None
        self.events.append(make_event(
            event_type=et, correlation_id=self.cid, causation_id=cause,
            timestamp_utc=self.state.timestamp_utc.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
            inputs=inputs, formula=formula, result=result, state_before=["NORMAL"],
            state_after=["NORMAL"], account_source=self.state.account_source,
            operation_id=operation_id, actor=SYNTHETIC_ACTOR, **kw))

    def equity_usdt(self) -> Decimal:
        s = self.state
        return s.cash_usdt + s.btc_total * s.price_btc_usdt

    def apply(self, ev) -> None:
        s = self.state
        if isinstance(ev, OrderFilled):
            cost = ev.quantity * ev.price + ev.fee_usdt
            if cost > s.cash_usdt:
                raise ValueError("ejecución sintética sin saldo (sin apalancamiento)")
            self.state = replace(s, cash_usdt=s.cash_usdt - cost, btc_total=s.btc_total + ev.quantity)
            self.entry_cost += cost
            self._ev("ORDER_EXECUTION", {"quantity": ev.quantity, "price": ev.price, "fee_usdt": ev.fee_usdt},
                     "Cash -= Q×P + fee; BTC += Q", {"cash_usdt": self.state.cash_usdt,
                                                    "btc_total": self.state.btc_total}, ev.operation_id,
                     position_size=ev.quantity)
        elif isinstance(ev, PositionClose):
            if ev.quantity > s.btc_total:
                raise ValueError("cierre sintético mayor que la posición")
            proceeds = ev.quantity * ev.price - ev.fee_usdt
            frac = ev.quantity / s.btc_total
            basis = self.entry_cost * frac
            pnl = proceeds - basis
            self.entry_cost -= basis
            self.state = replace(s, cash_usdt=s.cash_usdt + proceeds, btc_total=s.btc_total - ev.quantity)
            self.realized_pnl.append(pnl)
            self._ev("POSITION_CLOSE", {"quantity": ev.quantity, "price": ev.price, "fee_usdt": ev.fee_usdt,
                                        "entry_cost_basis": basis},
                     "PnL_neto = Q×P − fee_salida − coste_entrada(incl. fee)", {"net_pnl_usdt": pnl},
                     ev.operation_id)
            if pnl < 0:
                self._ev("REALIZED_LOSS", {"net_pnl_usdt": pnl}, "pérdida si PnL_neto < 0",
                         {"realized_loss_usdt": -pnl}, ev.operation_id)
        elif isinstance(ev, MarketUpdate):
            self.state = replace(s, price_btc_usdt=ev.price, timestamp_utc=ev.timestamp_utc,
                                 fx_timestamp_utc=ev.timestamp_utc)
            self._ev("EQUITY_UPDATE", {"price_btc_usdt": ev.price},
                     "Equity_USDT = USDT_disponible + BTC_total × Precio_BTC",
                     {"equity_usdt": self.equity_usdt()}, equity=self.equity_usdt())
        else:
            raise TypeError(f"evento sintético desconocido: {type(ev).__name__}")

    def consecutive_losses(self) -> int:
        n = 0
        for p in reversed(self.realized_pnl):
            if p < 0:
                n += 1
            else:
                break
        return n
