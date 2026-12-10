"""Puerto de precio, tipo de cambio y filtros (FEAT-029; la fuente real es de FEAT-030).

Fail-Closed: dato ausente, vencido (> 5 min), futuro, no finito o no positivo →
`DataUnavailable`. Nunca un valor por defecto.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Callable, Protocol

from swingpilot.risk.account import DataUnavailable

MAX_AGE = timedelta(minutes=5)
CANDLE_SPAN = timedelta(minutes=1)


@dataclass(frozen=True)
class Quote:
    value: Decimal
    timestamp_utc: datetime


@dataclass(frozen=True)
class Filters:
    step_size: Decimal
    min_qty: Decimal
    min_notional: Decimal  # USDT
    timestamp_utc: datetime


@dataclass(frozen=True)
class Candle:
    """Vela pública de 1 min BTC/USDT (DEC-044 Q65)."""
    open_utc: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal


class MarketPort(Protocol):
    def price_btc_usdt(self) -> Quote: ...
    def fx_usdt_mxn(self) -> Quote: ...       # MXN por 1 USDT
    def instrument_filters(self) -> Filters: ...


def positive(value, name: str) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite() or value <= 0:
        raise DataUnavailable(f"{name} no verificable: {value!r}")
    return value


def _fresh(ts, now: datetime, name: str, max_age: timedelta = MAX_AGE) -> None:
    if not isinstance(ts, datetime) or ts.tzinfo is None:
        raise DataUnavailable(f"{name}: marca de tiempo inválida")
    if not timedelta(0) <= now - ts <= max_age:
        raise DataUnavailable(f"{name} vencido")


def _fetch(getter, expected: type, name: str):
    try:
        data = getter()
    except Exception as exc:
        raise DataUnavailable(f"{name}: {type(exc).__name__}: {exc}") from exc
    if not isinstance(data, expected):
        raise DataUnavailable(f"{name} ausente")
    return data


def _after_read(now: datetime | Callable[[], datetime]) -> datetime:
    """Hora contra la que se mide la frescura. Se llama DESPUÉS de leer el dato: un reloj tomado
    antes da antigüedad negativa a lo fechado durante la lectura. En producción se pasa el reloj;
    un `datetime` fijo vale solo si el llamador ya lo tomó después de leer."""
    return now() if callable(now) else now


def read_price(market: MarketPort, now: datetime | Callable[[], datetime]) -> Quote:
    q = _fetch(lambda: market.price_btc_usdt(), Quote, "precio")
    positive(q.value, "precio")
    _fresh(q.timestamp_utc, _after_read(now), "precio")
    return q


def read_fx(market: MarketPort, now: datetime | Callable[[], datetime]) -> Quote:
    q = _fetch(lambda: market.fx_usdt_mxn(), Quote, "tipo de cambio")
    positive(q.value, "tipo de cambio")
    _fresh(q.timestamp_utc, _after_read(now), "tipo de cambio")
    return q


def read_filters(market: MarketPort, now: datetime | Callable[[], datetime], *,
                 any_age: bool = False) -> Filters:
    """`any_age` solo para las ventas de protección; una marca futura sigue siendo inválida."""
    f = _fetch(lambda: market.instrument_filters(), Filters, "filtros")
    for name in ("step_size", "min_qty", "min_notional"):
        positive(getattr(f, name), name)
    _fresh(f.timestamp_utc, _after_read(now), "filtros", timedelta.max if any_age else MAX_AGE)
    return f


def check_candle(candle: Candle, now: datetime) -> None:
    if not isinstance(candle, Candle):
        raise DataUnavailable("vela ausente")
    ts = candle.open_utc
    if not isinstance(ts, datetime) or ts.tzinfo is None:
        raise DataUnavailable("vela: marca de tiempo inválida")
    ts = ts.astimezone(timezone.utc)
    if ts.second or ts.microsecond or ts > now:
        raise DataUnavailable("vela: apertura no alineada al minuto o futura")
    o, h, l, c = (positive(getattr(candle, n), f"vela.{n}") for n in ("open", "high", "low", "close"))
    if not (l <= min(o, c) and max(o, c) <= h):
        raise DataUnavailable("vela incoherente")
