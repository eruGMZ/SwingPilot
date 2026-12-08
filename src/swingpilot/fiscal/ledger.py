"""Fiscal Ledger en SQLite (FEAT-031; REQ-G-110..114, api_contracts.md §7.1, DEC-044 Q63).

Un archivo es PAPER o REAL desde su creación (`ledger_meta`). PAPER usa archivo propio,
`exchange = 'PAPER'` y el tipo de cambio de Binance, marcado NO FISCAL en `ledger_meta`
(el DDL de `trades` no admite la marca). El libro REAL solo se crea con su esquema: no
registra ejecuciones mientras BANXICO/BCI no esté integrado.

Las filas nunca se actualizan ni se borran. FIFO consume los lotes en orden de registro.
Los importes se calculan en Decimal; las columnas DECIMAL de SQLite guardan REAL, por lo que
se rechaza todo valor de más de 15 cifras significativas (no sobreviviría la ida y vuelta).

Criterios no fijados por el contrato (revisables; el cálculo fiscal sigue sujeto a
REQ-G-P08): fecha_mxn en America/Mexico_City; redondeo ROUND_HALF_UP a la escala de cada
columna; costo_acum_mxn = costo en MXN de la cantidad de la fila (BUY: monto_mxn; SELL:
costo FIFO de lo vendido); ganancia_mxn = monto_mxn - costo FIFO, sin comisiones (quedan en
comisiones_mxn); en BUY es NULL. Pendiente del contador (REQ-G-P08): las comisiones constan solo
en comisiones_mxn, sin integrarse al costo ni a la ganancia.

El precio se redondea a 6 decimales; en cambio una cantidad con más de 8 decimales se rechaza
(redondearla descuadraría el FIFO).

Hora de la operación (`operation_time`): `executed_utc`; con vela disparadora,
max(apertura de la vela, `placed_utc` de la orden). Tipo de cambio: cierre de la vela de 1 min
USDTMXN de esa hora (`PublicMarketSources.fx_usdt_mxn_at`), nunca el vigente al registrar.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from swingpilot.execution.exchange import SIDES, Fill, Order
from swingpilot.paper.market import CANDLE_SPAN, MAX_AGE, Quote, positive
from swingpilot.risk.account import DataUnavailable

FISCAL_TZ = ZoneInfo("America/Mexico_City")
REAL_LEDGER_NAME = "trades.db"
ASSET = "BTC/USDT"
# columna -> (precisión, escala) de REQ-G-111
_SCALES = {"cantidad": (18, 8), "precio_usdt": (18, 6), "monto_usdt": (18, 4),
           "tc_mxn_usd": (10, 6), "monto_mxn": (18, 4), "comisiones_mxn": (10, 4),
           "costo_acum_mxn": (18, 4), "ganancia_mxn": (18, 4)}
_COLS = ("fecha_utc", "fecha_mxn", "activo", "accion", "cantidad", "precio_usdt", "monto_usdt",
         "tc_mxn_usd", "monto_mxn", "comisiones_mxn", "costo_acum_mxn", "ganancia_mxn",
         "metodo_costo", "exchange", "order_id")
_META = {
    "PAPER": {"kind": "PAPER", "fx_source": "BINANCE_USDTMXN", "fx_fiscal": "NO"},
    "REAL": {"kind": "REAL"},
}

_DDL = """
CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fecha_utc TIMESTAMP NOT NULL,
    fecha_mxn DATE NOT NULL,
    activo VARCHAR(10) NOT NULL,
    accion VARCHAR(4) NOT NULL CHECK (accion IN ('BUY','SELL')),
    cantidad DECIMAL(18,8) NOT NULL,
    precio_usdt DECIMAL(18,6) NOT NULL,
    monto_usdt DECIMAL(18,4) NOT NULL,
    tc_mxn_usd DECIMAL(10,6) NOT NULL,
    monto_mxn DECIMAL(18,4) NOT NULL,
    comisiones_mxn DECIMAL(10,4) DEFAULT 0,
    costo_acum_mxn DECIMAL(18,4),
    ganancia_mxn DECIMAL(18,4),
    metodo_costo VARCHAR(10) DEFAULT 'FIFO',
    exchange VARCHAR(20) DEFAULT 'Binance',
    order_id VARCHAR(64) UNIQUE NOT NULL
);
CREATE INDEX IF NOT EXISTS trades_fecha_mxn ON trades(fecha_mxn);
CREATE INDEX IF NOT EXISTS trades_activo ON trades(activo);
CREATE INDEX IF NOT EXISTS trades_accion ON trades(accion);
CREATE VIEW IF NOT EXISTS resumen_anual AS
    SELECT strftime('%Y', fecha_mxn) AS anio_fiscal,
           ROUND(SUM(ganancia_mxn), 4) AS ganancia_neta_mxn,
           COUNT(*) AS total_ventas,
           COUNT(CASE WHEN ganancia_mxn > 0 THEN 1 END) AS trades_ganancia,
           COUNT(CASE WHEN ganancia_mxn < 0 THEN 1 END) AS trades_perdida
    FROM trades WHERE accion = 'SELL' GROUP BY anio_fiscal;
-- ROUND: sin él, la suma en coma flotante deja residuos > 0 en posiciones cerradas.
CREATE VIEW IF NOT EXISTS posicion_abierta AS
    SELECT activo,
           ROUND(SUM(CASE accion WHEN 'BUY' THEN cantidad ELSE -cantidad END), 8) AS cantidad_neta,
           ROUND(SUM(CASE accion WHEN 'BUY' THEN costo_acum_mxn ELSE -costo_acum_mxn END), 4)
               AS costo_acum_mxn
    FROM trades GROUP BY activo HAVING cantidad_neta > 0;
CREATE TABLE IF NOT EXISTS ledger_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS trades_no_update BEFORE UPDATE ON trades
BEGIN SELECT RAISE(ABORT, 'trades es inmutable: UPDATE prohibido'); END;
CREATE TRIGGER IF NOT EXISTS trades_no_delete BEFORE DELETE ON trades
BEGIN SELECT RAISE(ABORT, 'trades es inmutable: DELETE prohibido'); END;
CREATE TRIGGER IF NOT EXISTS ledger_meta_no_update BEFORE UPDATE ON ledger_meta
BEGIN SELECT RAISE(ABORT, 'ledger_meta es inmutable'); END;
CREATE TRIGGER IF NOT EXISTS ledger_meta_no_delete BEFORE DELETE ON ledger_meta
BEGIN SELECT RAISE(ABORT, 'ledger_meta es inmutable'); END;
-- Cubre INSERT OR REPLACE desde conexiones sin recursive_triggers.
CREATE TRIGGER IF NOT EXISTS trades_no_replace BEFORE INSERT ON trades
WHEN EXISTS (SELECT 1 FROM trades WHERE id = NEW.id OR order_id = NEW.order_id)
BEGIN SELECT RAISE(ABORT, 'UNIQUE constraint: id u order_id ya existe; trades es inmutable'); END;
-- PAPER solo en un libro PAPER, y un libro PAPER solo admite PAPER.
CREATE TRIGGER IF NOT EXISTS trades_mode_guard BEFORE INSERT ON trades
WHEN (NEW.exchange IS 'PAPER') IS NOT
     ((SELECT value FROM ledger_meta WHERE key = 'kind') IS 'PAPER')
BEGIN SELECT RAISE(ABORT, 'exchange incompatible con el tipo de libro'); END;
"""
# Se crea después de las marcas, en la misma transacción.
_SEAL = """
CREATE TRIGGER IF NOT EXISTS ledger_meta_no_insert BEFORE INSERT ON ledger_meta
BEGIN SELECT RAISE(ABORT, 'ledger_meta es inmutable'); END;
"""


class LedgerError(RuntimeError):
    """Registro rechazado: no se escribe ninguna fila."""


class UnsupportedFills(LedgerError):
    """Orden sin un único relleno completo. El contrato no define cómo registrar parciales."""


def _fit(value: Decimal, column: str) -> Decimal:
    precision, scale = _SCALES[column]
    out = value.quantize(Decimal(1).scaleb(-scale), rounding=ROUND_HALF_UP)
    if out and (out.adjusted() >= precision - scale or len(out.normalize().as_tuple().digits) > 15):
        raise LedgerError(f"{column}: {out} excede la precisión almacenable")
    return out


def operation_time(order: Order, fill: Fill) -> datetime:
    """Hora UTC de la operación; con ella se pide el tipo de cambio."""
    times = ((fill.executed_utc,) if fill.candle_open_utc is None
             else (fill.candle_open_utc, order.placed_utc))
    if any(not isinstance(t, datetime) or t.tzinfo is None for t in times):
        raise LedgerError("ejecución sin zona horaria")
    return max(times).astimezone(timezone.utc)


def _stored(value, column: str) -> Decimal:
    return _fit(Decimal(str(value)), column)


class FiscalLedger:
    def __init__(self, path: str | Path, *, kind: str):
        if kind not in _META:
            raise ValueError(f"tipo de libro desconocido: {kind!r}")
        path = Path(path).resolve()  # un enlace simbólico no elude la guarda
        if kind == "PAPER" and path.name.casefold() == REAL_LEDGER_NAME:
            raise LedgerError(f"PAPER nunca escribe en {REAL_LEDGER_NAME}")
        # Un enlace duro (p. ej. a un trades.db vacío) comparte inodo y no se ve en el nombre.
        if kind == "PAPER" and path.exists() and path.stat().st_nlink > 1:
            raise LedgerError(f"PAPER no admite archivos con enlaces duros: {path}")
        self.kind = kind
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), isolation_level=None)
        try:
            self._open()
        except BaseException:
            self._db.close()
            raise

    def _open(self) -> None:
        tables = {r[0] for r in self._db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if tables:  # antes de escribir nada: el archivo existente debe ser de este tipo
            meta = (dict(self._db.execute("SELECT key, value FROM ledger_meta"))
                    if "ledger_meta" in tables else None)
            if meta != _META[self.kind]:
                raise LedgerError(f"el archivo no es un libro {self.kind}")
        self._db.execute("PRAGMA synchronous=FULL")
        self._db.execute("PRAGMA recursive_triggers=ON")  # cubre INSERT OR REPLACE
        if not tables:  # esquema y marca en una sola transacción
            marks = "".join(f"INSERT INTO ledger_meta VALUES ('{k}','{v}');\n"
                            for k, v in _META[self.kind].items())
            self._db.executescript(f"BEGIN IMMEDIATE;\n{_DDL}\n{marks}{_SEAL}COMMIT;")

    def close(self) -> None:
        self._db.close()

    def rows(self) -> list[dict]:
        cur = self._db.execute(f"SELECT id, {', '.join(_COLS)} FROM trades ORDER BY id")
        out = []
        for values in cur:
            row = dict(zip(("id", *_COLS), values))
            for column in _SCALES:
                if row[column] is not None:
                    row[column] = _stored(row[column], column)
            out.append(row)
        return out

    def record_fill(self, order: Order, fills: list[Fill], fx: Quote | None, *,
                    now: datetime) -> bool:
        """Registra una orden confirmada como FILLED con un único relleno. True si insertó;
        False si esa misma ejecución ya estaba registrada (no exige tipo de cambio vigente)."""
        if self.kind != "PAPER":
            raise LedgerError("libro REAL: sin fuente fiscal de tipo de cambio (BANXICO/BCI)")
        fill = self._single_fill(order, fills)
        when = operation_time(order, fill)
        quantity = positive(fill.quantity, "cantidad")
        if _fit(quantity, "cantidad") != quantity:
            raise LedgerError(f"cantidad con más de 8 decimales: {quantity}")
        price = _fit(positive(fill.price, "precio"), "precio_usdt")
        fee = fill.fee_usdt
        if not isinstance(fee, Decimal) or not fee.is_finite() or fee < 0:
            raise LedgerError(f"comisión inválida: {fee!r}")
        row = {"fecha_utc": when.isoformat(timespec="microseconds"),
               "fecha_mxn": when.astimezone(FISCAL_TZ).date().isoformat(),
               "activo": ASSET, "accion": fill.side, "cantidad": quantity, "precio_usdt": price,
               "monto_usdt": _fit(quantity * price, "monto_usdt"), "metodo_costo": "FIFO",
               "exchange": "PAPER", "order_id": order.client_order_id}
        self._db.execute("BEGIN IMMEDIATE")
        try:
            inserted = self._insert_once(row, fill, fx, when, now)
            self._db.execute("COMMIT")
        except BaseException:
            self._db.execute("ROLLBACK")
            raise
        return inserted

    @staticmethod
    def _single_fill(order: Order, fills: list[Fill]) -> Fill:
        if order.status != "FILLED" or len(fills) != 1:
            raise UnsupportedFills(
                f"{order.client_order_id}: estado {order.status}, {len(fills)} rellenos")
        fill = fills[0]
        if (fill.client_order_id != order.client_order_id or fill.side != order.side
                or order.side not in SIDES
                or not fill.quantity == order.quantity == order.filled_quantity):
            raise LedgerError(f"{order.client_order_id}: relleno incoherente con la orden")
        return fill

    def _insert_once(self, row: dict, fill: Fill, fx: Quote | None, when: datetime,
                     now: datetime) -> bool:
        existing = next((r for r in self.rows() if r["order_id"] == row["order_id"]), None)
        if existing is not None:
            same = ("fecha_utc", "accion", "cantidad", "precio_usdt", "monto_usdt")
            fee = _fit(fill.fee_usdt * existing["tc_mxn_usd"], "comisiones_mxn")
            if any(existing[k] != row[k] for k in same) or existing["comisiones_mxn"] != fee:
                raise LedgerError(f"{row['order_id']}: ya registrada con otros datos")
            return False
        rate = self._rate(fx, when, now)
        row["tc_mxn_usd"] = rate
        row["monto_mxn"] = _fit(row["monto_usdt"] * rate, "monto_mxn")
        row["comisiones_mxn"] = _fit(fill.fee_usdt * rate, "comisiones_mxn")
        self._cost(row, when)
        self._db.execute(
            f"INSERT INTO trades({', '.join(_COLS)}) VALUES ({','.join('?' * len(_COLS))})",
            [str(v) if isinstance(v, Decimal) else v for v in (row[c] for c in _COLS)])
        return True

    @staticmethod
    def _rate(fx: Quote | None, when: datetime, now: datetime) -> Decimal:
        """`fx.timestamp_utc` es la apertura de la vela de 1 min usada: la de la operación o una
        anterior a no más de 5 min (REQ-G-P02). La vela de la operación debe estar cerrada."""
        if not isinstance(fx, Quote):
            raise DataUnavailable("tipo de cambio ausente")
        ts = fx.timestamp_utc
        if (not isinstance(ts, datetime) or ts.tzinfo is None or ts.second or ts.microsecond
                or not timedelta(0) <= when - ts <= MAX_AGE):
            raise DataUnavailable("tipo de cambio que no corresponde a la hora de la operación")
        if when.replace(second=0, microsecond=0) + CANDLE_SPAN > now:
            raise DataUnavailable("tipo de cambio: la vela de la operación no ha cerrado")
        return _fit(positive(fx.value, "tipo de cambio"), "tc_mxn_usd")

    def _cost(self, row: dict, when: datetime) -> None:
        lots: list[list[Decimal]] = []  # [cantidad restante, costo MXN restante]
        latest = None
        for r in self.rows():
            ts = datetime.fromisoformat(r["fecha_utc"])
            latest = ts if latest is None else max(latest, ts)
            if r["accion"] == "BUY":
                lots.append([r["cantidad"], r["costo_acum_mxn"]])
            else:
                self._consume(lots, r["cantidad"])
        # Tolerancia menor de 1 min entre horas de operación consecutivas.
        if latest is not None and when <= latest - CANDLE_SPAN:
            raise LedgerError(f"{row['order_id']}: anterior a operaciones ya registradas")
        if row["accion"] == "BUY":
            row["costo_acum_mxn"], row["ganancia_mxn"] = row["monto_mxn"], None
        else:
            cost = self._consume(lots, row["cantidad"])
            row["costo_acum_mxn"] = cost
            row["ganancia_mxn"] = _fit(row["monto_mxn"] - cost, "ganancia_mxn")

    @staticmethod
    def _consume(lots: list[list[Decimal]], quantity: Decimal) -> Decimal:
        total = Decimal(0)
        while quantity > 0:
            if not lots:
                raise LedgerError("venta sin compras suficientes registradas")
            held, cost = lots[0]
            take = min(held, quantity)
            part = cost if take == held else _fit(cost * take / held, "costo_acum_mxn")
            total += part
            quantity -= take
            if take == held:
                lots.pop(0)
            else:
                lots[0] = [held - take, cost - part]
        return _fit(total, "costo_acum_mxn")
