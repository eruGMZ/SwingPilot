"""Exchange simulado con estado durable (FEAT-029; AC-029-1..4 y 7).

Su almacén SQLite representa a Binance: archivo propio, nunca state.db. Cada cambio (orden,
saldos, ejecuciones) es una sola transacción; las ejecuciones son append-only. Aritmética
Decimal guardada como texto. Comisión y slippage salen de la configuración del sizing.

Modelo de ejecución (DEC-044 Q59, REQ-G-109, DEC-045 punto 3): MARKET al precio público con
slippage adverso; stop y take-profit sobre velas de 1 min, al nivel o a la apertura si hubo
hueco; en la vela que contiene la colocación no hay hueco (stop a min(nivel, máximo),
take-profit al nivel); si una vela toca ambos, primero el stop. Un stop o take-profit que el
precio vigente ya cruzó se rechaza; sin precio vigente se acepta (REQ-G-031(c)).

Filtros: BUY exige filtros vigentes; las ventas (stop, OCO, MARKET SELL) validan contra los
últimos conocidos, de cualquier antigüedad, persistidos en este almacén.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Callable

from swingpilot.execution.exchange import (MAX_CLIENT_ORDER_ID, OPEN_STATUSES, SIDES, Balances,
                                           DuplicateClientOrderId, Fill, Order, OrderRejected)
from swingpilot.paper.market import (CANDLE_SPAN, Candle, Filters, MarketPort, check_candle,
                                     read_filters, read_price)
from swingpilot.risk.account import DataUnavailable
from swingpilot.risk.manager import RiskConfig, effective_fee_rate

ZERO = Decimal("0")

_DDL = """
CREATE TABLE IF NOT EXISTS account (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    usdt_free TEXT NOT NULL, btc_free TEXT NOT NULL, btc_locked TEXT NOT NULL,
    init_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS filters (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    step_size TEXT NOT NULL, min_qty TEXT NOT NULL, min_notional TEXT NOT NULL,
    timestamp_utc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS watermark (
    id INTEGER PRIMARY KEY CHECK (id = 1), candle_open_utc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS orders (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    client_order_id TEXT NOT NULL UNIQUE,
    side TEXT NOT NULL, order_type TEXT NOT NULL, quantity TEXT NOT NULL,
    filled_quantity TEXT NOT NULL, level_price TEXT, status TEXT NOT NULL,
    oco_id TEXT, placed_utc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS fills (
    fill_id INTEGER PRIMARY KEY AUTOINCREMENT,
    client_order_id TEXT NOT NULL, side TEXT NOT NULL, quantity TEXT NOT NULL,
    price TEXT NOT NULL, fee_usdt TEXT NOT NULL, executed_utc TEXT NOT NULL,
    candle_open_utc TEXT
);
CREATE TRIGGER IF NOT EXISTS fills_no_update BEFORE UPDATE ON fills
BEGIN SELECT RAISE(ABORT, 'fills es inmutable: UPDATE prohibido'); END;
CREATE TRIGGER IF NOT EXISTS fills_no_delete BEFORE DELETE ON fills
BEGIN SELECT RAISE(ABORT, 'fills es inmutable: DELETE prohibido'); END;
"""

_ORDER_COLS = ("client_order_id, side, order_type, quantity, filled_quantity, level_price, "
               "status, oco_id, placed_utc")


class PartialFillForbidden(RuntimeError):
    """La inyección de parciales es solo de pruebas (DEC-044 Q60)."""


@dataclass
class _Wallet:
    usdt_free: Decimal
    btc_free: Decimal
    btc_locked: Decimal


def _order(row) -> Order:
    return Order(row[0], row[1], row[2], Decimal(row[3]), Decimal(row[4]),
                 None if row[5] is None else Decimal(row[5]), row[6], row[7],
                 datetime.fromisoformat(row[8]))


class SimulatedExchange:
    def __init__(self, path: str | Path, *, market: MarketPort, run_mode: str | None,
                 config: RiskConfig = RiskConfig(),
                 clock: Callable[[], datetime] | None = None,
                 test_fill_policy: Callable[[Order], Decimal] | None = None):
        """`run_mode` None solo en pruebas; en ejecución solo PAPER. `test_fill_policy`
        (cantidad a rellenar de una orden) exige run_mode None."""
        if run_mode not in (None, "PAPER"):
            raise ValueError(f"el exchange simulado solo opera en PAPER, no en {run_mode!r}")
        if test_fill_policy is not None and run_mode is not None:
            raise PartialFillForbidden(f"parciales no seleccionables en modo {run_mode}")
        if Path(path).name == "state.db":
            raise ValueError("el exchange simulado usa su propio almacén, nunca state.db")
        self._market = market
        self._cfg = config
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._fill_policy = test_fill_policy
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), isolation_level=None)
        self._db.execute("PRAGMA synchronous=FULL")
        self._db.execute("PRAGMA recursive_triggers=ON")
        self._db.executescript(_DDL)

    @property
    def config(self) -> RiskConfig:
        return self._cfg

    def close(self) -> None:
        self._db.close()

    @contextmanager
    def _tx(self):
        self._db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self._db.execute("COMMIT")
        except BaseException:
            self._db.execute("ROLLBACK")
            raise

    # ---------------------------------------------------------------- cuenta
    def initialize(self, usdt: Decimal, record: dict) -> bool:
        """Capital inicial, una sola vez (propio del simulador). False si ya existía."""
        if not isinstance(usdt, Decimal) or not usdt.is_finite() or usdt <= 0:
            raise ValueError("capital inicial no positivo")
        with self._tx():
            if self.initial_record() is not None:
                return False
            self._db.execute("INSERT INTO account VALUES (1,?,?,?,?)",
                             (str(usdt), "0", "0", json.dumps(record, sort_keys=True)))
        return True

    def initial_record(self) -> dict | None:
        row = self._db.execute("SELECT init_json FROM account WHERE id=1").fetchone()
        return None if row is None else json.loads(row[0])

    def _wallet(self) -> _Wallet:
        row = self._db.execute("SELECT usdt_free, btc_free, btc_locked FROM account WHERE id=1").fetchone()
        if row is None:
            raise DataUnavailable("cuenta de Paper no inicializada")
        return _Wallet(*(Decimal(v) for v in row))

    def _save_wallet(self, w: _Wallet) -> None:
        if min(w.usdt_free, w.btc_free, w.btc_locked) < 0:
            raise OrderRejected("saldo insuficiente: ningún saldo puede quedar negativo")
        self._db.execute("UPDATE account SET usdt_free=?, btc_free=?, btc_locked=? WHERE id=1",
                         (str(w.usdt_free), str(w.btc_free), str(w.btc_locked)))

    def balances(self) -> Balances:
        w = self._wallet()
        return Balances(w.usdt_free, w.btc_free, w.btc_locked, self._clock())

    # ---------------------------------------------------------------- consulta
    def get_order(self, client_order_id: str) -> Order | None:
        row = self._db.execute(f"SELECT {_ORDER_COLS} FROM orders WHERE client_order_id=?",
                               (client_order_id,)).fetchone()
        return None if row is None else _order(row)

    def open_orders(self) -> list[Order]:
        rows = self._db.execute(f"SELECT {_ORDER_COLS} FROM orders WHERE status IN (?,?) ORDER BY seq",
                                OPEN_STATUSES).fetchall()
        return [_order(r) for r in rows]

    def fills(self, client_order_id: str | None = None) -> list[Fill]:
        rows = self._db.execute(
            "SELECT fill_id, client_order_id, side, quantity, price, fee_usdt, executed_utc, "
            "candle_open_utc FROM fills WHERE ?1 IS NULL OR client_order_id=?1 ORDER BY fill_id",
            (client_order_id,)).fetchall()
        return [Fill(r[0], r[1], r[2], Decimal(r[3]), Decimal(r[4]), Decimal(r[5]),
                     datetime.fromisoformat(r[6]),
                     None if r[7] is None else datetime.fromisoformat(r[7])) for r in rows]

    # ---------------------------------------------------------------- envío
    @staticmethod
    def _check_id(cid) -> None:
        if not isinstance(cid, str) or not 0 < len(cid) <= MAX_CLIENT_ORDER_ID:
            raise OrderRejected(f"identificador de cliente inválido (1..{MAX_CLIENT_ORDER_ID}): {cid!r}")

    @staticmethod
    def _check_decimal(value, name: str) -> None:
        if not isinstance(value, Decimal) or not value.is_finite() or value <= 0:
            raise OrderRejected(f"{name} debe ser un Decimal finito y positivo: {value!r}")

    def _existing(self, cid: str, side: str, order_type: str, quantity: Decimal,
                  level: Decimal | None, oco: bool) -> Order | None:
        o = self.get_order(cid)
        if o is None:
            return None
        if (o.side, o.order_type, o.quantity, o.level_price, o.oco_id is not None) != (
                side, order_type, quantity, level, oco):
            raise DuplicateClientOrderId(f"{cid}: ya existe con otros parámetros")
        return o

    def _remember_filters(self, now: datetime) -> None:
        """Persiste los filtros que el puerto entregue, si son más recientes. Fuera de la
        transacción de la orden: un rechazo no los descarta."""
        try:
            f = read_filters(self._market, now, any_age=True)
        except DataUnavailable:
            return
        with self._tx():
            known = self._known_filters()
            if known is None or f.timestamp_utc > known.timestamp_utc:
                self._db.execute("INSERT OR REPLACE INTO filters VALUES (1,?,?,?,?)",
                                 (str(f.step_size), str(f.min_qty), str(f.min_notional),
                                  f.timestamp_utc.astimezone(timezone.utc).isoformat()))

    def _known_filters(self) -> Filters | None:
        row = self._db.execute("SELECT step_size, min_qty, min_notional, timestamp_utc "
                               "FROM filters WHERE id=1").fetchone()
        if row is None:
            return None
        return Filters(*(Decimal(v) for v in row[:3]), datetime.fromisoformat(row[3]))

    def _check_filters(self, side: str, quantity: Decimal, price: Decimal, now: datetime) -> None:
        f = read_filters(self._market, now) if side == "BUY" else self._known_filters()
        if f is None:
            raise OrderRejected("filtros del instrumento nunca conocidos")
        if quantity % f.step_size != 0:
            raise OrderRejected(f"stepSize: {quantity} no es múltiplo de {f.step_size}")
        if quantity < f.min_qty:
            raise OrderRejected(f"minQty: {quantity} < {f.min_qty}")
        if quantity * price < f.min_notional:
            raise OrderRejected(f"minNotional: {quantity * price} < {f.min_notional}")

    def _insert(self, cid, side, order_type, quantity, level, oco_id, now) -> Order:
        self._db.execute(f"INSERT INTO orders({_ORDER_COLS}) VALUES (?,?,?,?,?,?,?,?,?)",
                         (cid, side, order_type, str(quantity), "0",
                          None if level is None else str(level), "NEW", oco_id, now.isoformat()))
        return Order(cid, side, order_type, quantity, ZERO, level, "NEW", oco_id, now)

    def _reject_if_triggered(self, now: datetime, stop_price: Decimal,
                             take_profit_price: Decimal | None = None) -> None:
        try:
            price = read_price(self._market, now).value
        except DataUnavailable:
            return  # la protección debe poder colocarse sin precio
        if stop_price >= price:
            raise OrderRejected(f"stop {stop_price} >= precio {price}: se dispararía de inmediato")
        if take_profit_price is not None and take_profit_price <= price:
            raise OrderRejected(
                f"take-profit {take_profit_price} <= precio {price}: se dispararía de inmediato")

    def submit_market(self, client_order_id: str, side: str, quantity: Decimal) -> Order:
        self._check_id(client_order_id)
        if side not in SIDES:
            raise OrderRejected(f"lado desconocido: {side!r}")
        self._check_decimal(quantity, "cantidad")
        self._remember_filters(self._clock())
        with self._tx():
            existing = self._existing(client_order_id, side, "MARKET", quantity, None, False)
            if existing is not None:
                return existing
            now = self._clock()
            price = read_price(self._market, now).value
            self._check_filters(side, quantity, price, now)
            slip = self._cfg.slippage_rate
            fill_price = price * (1 + slip if side == "BUY" else 1 - slip)
            w = self._wallet()
            # la orden completa debe ser cubrible, aunque el relleno sea parcial
            if side == "BUY":
                fee = effective_fee_rate(None, self._cfg)
                if quantity * fill_price * (1 + fee) > w.usdt_free:
                    raise OrderRejected("efectivo insuficiente")
            else:
                if quantity > w.btc_free:
                    raise OrderRejected("BTC libre insuficiente")
                w.btc_free -= quantity
                w.btc_locked += quantity
                self._save_wallet(w)
            order = self._insert(client_order_id, side, "MARKET", quantity, None, None, now)
            self._execute(order, fill_price, now, None)
        return self.get_order(client_order_id)

    def submit_stop_loss(self, client_order_id: str, quantity: Decimal, stop_price: Decimal) -> Order:
        self._check_id(client_order_id)
        self._check_decimal(quantity, "cantidad")
        self._check_decimal(stop_price, "precio de stop")
        self._remember_filters(self._clock())
        with self._tx():
            existing = self._existing(client_order_id, "SELL", "STOP_LOSS", quantity, stop_price, False)
            if existing is not None:
                return existing
            now = self._clock()
            self._reject_if_triggered(now, stop_price)
            self._check_filters("SELL", quantity, stop_price, now)
            self._lock_btc(quantity)
            return self._insert(client_order_id, "SELL", "STOP_LOSS", quantity, stop_price, None, now)

    def submit_oco(self, *, stop_client_order_id: str, take_profit_client_order_id: str,
                   quantity: Decimal, stop_price: Decimal,
                   take_profit_price: Decimal) -> tuple[Order, Order]:
        sid, tid = stop_client_order_id, take_profit_client_order_id
        self._check_id(sid)
        self._check_id(tid)
        if sid == tid:
            raise DuplicateClientOrderId("las dos piernas de la OCO exigen identificadores distintos")
        self._check_decimal(quantity, "cantidad")
        self._check_decimal(stop_price, "precio de stop")
        self._check_decimal(take_profit_price, "precio de take-profit")
        if stop_price >= take_profit_price:
            raise OrderRejected("OCO: el stop debe estar por debajo del take-profit")
        self._remember_filters(self._clock())
        with self._tx():
            stop = self._existing(sid, "SELL", "STOP_LOSS", quantity, stop_price, True)
            tp = self._existing(tid, "SELL", "TAKE_PROFIT", quantity, take_profit_price, True)
            if stop is not None or tp is not None:
                if stop is None or tp is None or stop.oco_id != tp.oco_id:
                    raise DuplicateClientOrderId("OCO: identificador ya usado por otra orden")
                return stop, tp
            now = self._clock()
            self._reject_if_triggered(now, stop_price, take_profit_price)
            self._check_filters("SELL", quantity, stop_price, now)
            self._check_filters("SELL", quantity, take_profit_price, now)
            self._lock_btc(quantity)  # una sola vez para las dos piernas
            return (self._insert(sid, "SELL", "STOP_LOSS", quantity, stop_price, sid, now),
                    self._insert(tid, "SELL", "TAKE_PROFIT", quantity, take_profit_price, sid, now))

    def _lock_btc(self, quantity: Decimal) -> None:
        w = self._wallet()
        if quantity > w.btc_free:
            raise OrderRejected("BTC libre insuficiente")
        w.btc_free -= quantity
        w.btc_locked += quantity
        self._save_wallet(w)

    def cancel(self, client_order_id: str) -> Order:
        """Cancelar una pierna de una OCO cancela las dos y libera el BTC una vez."""
        with self._tx():
            order = self.get_order(client_order_id)
            if order is None or order.status not in OPEN_STATUSES:
                raise OrderRejected(f"{client_order_id}: no hay orden abierta que cancelar")
            if order.side == "SELL":
                remaining = order.quantity - order.filled_quantity
                w = self._wallet()
                w.btc_locked -= remaining
                w.btc_free += remaining
                self._save_wallet(w)
            self._db.execute("UPDATE orders SET status='CANCELED' WHERE status IN (?,?) AND "
                             "(client_order_id=? OR oco_id=?)",
                             (*OPEN_STATUSES, client_order_id, order.oco_id))
        return self.get_order(client_order_id)

    # ---------------------------------------------------------------- ejecución
    def last_candle_open(self) -> datetime | None:
        """Apertura de la última vela de 1 min procesada (marca durable), o None."""
        row = self._db.execute("SELECT candle_open_utc FROM watermark WHERE id=1").fetchone()
        return None if row is None else datetime.fromisoformat(row[0])

    def process_candle(self, candle: Candle) -> list[Fill]:
        """Evalúa stops y take-profits abiertos contra una vela de 1 min (propio del simulador).

        La vela debe estar cerrada (si no, `DataUnavailable`, sin efecto). La marca de la última
        apertura procesada se guarda en la misma transacción que los rellenos: una vela con
        apertura <= marca no hace nada. No se exige contigüidad (los datos reales tienen huecos):
        quien llama entrega las velas en orden."""
        now = self._clock()
        check_candle(candle, now)
        open_utc = candle.open_utc.astimezone(timezone.utc)
        if open_utc + CANDLE_SPAN > now:
            raise DataUnavailable("vela sin cerrar")
        last = self._db.execute("SELECT COALESCE(MAX(fill_id), 0) FROM fills").fetchone()[0]
        with self._tx():
            mark = self._db.execute("SELECT candle_open_utc FROM watermark WHERE id=1").fetchone()
            if mark is not None and open_utc <= datetime.fromisoformat(mark[0]):
                return []
            self._db.execute("INSERT OR REPLACE INTO watermark VALUES (1,?)", (open_utc.isoformat(),))
            triggered = [o for o in self.open_orders() if o.order_type != "MARKET"
                         and candle.open_utc + CANDLE_SPAN > o.placed_utc]
            triggered.sort(key=lambda o: o.order_type != "STOP_LOSS")  # primero el stop
            for o in triggered:
                o = self.get_order(o.client_order_id)  # la otra pierna pudo cancelarla
                if o.status not in OPEN_STATUSES:
                    continue
                stop = o.order_type == "STOP_LOSS"
                if not (candle.low <= o.level_price if stop else candle.high >= o.level_price):
                    continue
                base = o.level_price
                if candle.open_utc > o.placed_utc:  # vela posterior: posible hueco
                    base = min(base, candle.open) if stop else max(base, candle.open)
                elif stop:  # vela de colocación: nunca por encima de lo negociado
                    base = min(base, candle.high)
                self._execute(o, base * (1 - self._cfg.slippage_rate), now, candle.open_utc)
        return [f for f in self.fills() if f.fill_id > last]

    def _execute(self, order: Order, price: Decimal, now: datetime,
                 candle_open: datetime | None) -> None:
        """Dentro de una transacción. En SELL la cantidad ya está bloqueada."""
        remaining = order.quantity - order.filled_quantity
        qty = remaining
        if self._fill_policy is not None:
            qty = self._fill_policy(order)
            if not isinstance(qty, Decimal) or not ZERO <= qty <= remaining:
                raise ValueError(f"relleno de prueba fuera de rango: {qty!r}")
        if qty == 0:
            return
        fee = qty * price * effective_fee_rate(None, self._cfg)
        w = self._wallet()
        if order.side == "BUY":
            w.usdt_free -= qty * price + fee
            w.btc_free += qty
        else:
            w.btc_locked -= qty
            w.usdt_free += qty * price - fee
        self._save_wallet(w)
        self._db.execute(
            "INSERT INTO fills(client_order_id, side, quantity, price, fee_usdt, executed_utc, "
            "candle_open_utc) VALUES (?,?,?,?,?,?,?)",
            (order.client_order_id, order.side, str(qty), str(price), str(fee), now.isoformat(),
             None if candle_open is None else candle_open.isoformat()))
        filled = order.filled_quantity + qty
        self._db.execute("UPDATE orders SET filled_quantity=?, status=? WHERE client_order_id=?",
                         (str(filled), "FILLED" if filled == order.quantity else "PARTIALLY_FILLED",
                          order.client_order_id))
        if order.oco_id is not None:  # al ejecutarse una pierna se cancela la otra
            self._db.execute("UPDATE orders SET status='CANCELED' WHERE oco_id=? AND client_order_id<>? "
                             "AND status IN (?,?)", (order.oco_id, order.client_order_id, *OPEN_STATUSES))
