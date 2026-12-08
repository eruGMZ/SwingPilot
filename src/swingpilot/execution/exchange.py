"""Interfaz de exchange única (FEAT-029, AC-029-1; IMPL-5_plan §1).

IMPL-5 entrega solo la implementación simulada (`swingpilot.paper`). Toda orden lleva un
identificador de cliente (≤ 36 caracteres) que aporta quien llama: repetirlo con los mismos
parámetros devuelve la orden existente; con otros parámetros se rechaza. Nunca hay una
segunda orden. Una orden rechazada no queda registrada (consultarla devuelve None).

Los `submit_*` pueden lanzar `OrderRejected` o `DataUnavailable` (dato necesario no
verificable); en ambos casos no cambia ningún estado. Tras `OrderRejected` quien llama nunca
reenvía la orden.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Protocol

MAX_CLIENT_ORDER_ID = 36
SIDES = ("BUY", "SELL")
ORDER_TYPES = ("MARKET", "STOP_LOSS", "TAKE_PROFIT")
OPEN_STATUSES = ("NEW", "PARTIALLY_FILLED")
ORDER_STATUSES = OPEN_STATUSES + ("FILLED", "CANCELED")


class OrderRejected(RuntimeError):
    """El exchange rechaza la orden o la cancelación; no cambia ningún estado."""


class DuplicateClientOrderId(OrderRejected):
    """Identificador de cliente ya usado por una orden con otros parámetros."""


@dataclass(frozen=True)
class Order:
    client_order_id: str
    side: str
    order_type: str
    quantity: Decimal
    filled_quantity: Decimal
    level_price: Decimal | None   # nivel de STOP_LOSS / TAKE_PROFIT; None en MARKET
    status: str
    oco_id: str | None            # común a las dos piernas de una OCO
    placed_utc: datetime


@dataclass(frozen=True)
class Fill:
    fill_id: int
    client_order_id: str
    side: str
    quantity: Decimal
    price: Decimal                # incluye el slippage
    fee_usdt: Decimal
    executed_utc: datetime
    candle_open_utc: datetime | None  # vela que disparó el relleno; None en MARKET


@dataclass(frozen=True)
class Balances:
    usdt_free: Decimal
    btc_free: Decimal
    btc_locked: Decimal
    timestamp_utc: datetime

    @property
    def btc_total(self) -> Decimal:
        return self.btc_free + self.btc_locked


class Exchange(Protocol):
    def submit_market(self, client_order_id: str, side: str, quantity: Decimal) -> Order: ...
    def submit_stop_loss(self, client_order_id: str, quantity: Decimal, stop_price: Decimal) -> Order: ...
    def submit_oco(self, *, stop_client_order_id: str, take_profit_client_order_id: str,
                   quantity: Decimal, stop_price: Decimal,
                   take_profit_price: Decimal) -> tuple[Order, Order]: ...
    def get_order(self, client_order_id: str) -> Order | None: ...
    def cancel(self, client_order_id: str) -> Order: ...
    def open_orders(self) -> list[Order]: ...
    def balances(self) -> Balances: ...
    def fills(self, client_order_id: str | None = None) -> list[Fill]: ...
