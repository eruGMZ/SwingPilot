"""Fuentes públicas de precio, tipo de cambio, filtros y velas de 1 min (FEAT-030;
REQ-G-P01/P02/P05, DEC-044 Q65).

Implementa `paper.market.MarketPort`. Sin caché: cada llamada lee de nuevo. Todo fallo es
`DataUnavailable`; nunca un valor por defecto. Cada lectura HTTP admite 1 reintento, solo
ante errores transitorios (REQ-G-034).
"""
from __future__ import annotations

import http.client
import time
import urllib.error
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Callable

from swingpilot.paper.market import MAX_AGE, Candle, Filters, Quote, check_candle, positive
from swingpilot.risk.account import DataUnavailable

from .binance_public import KLINES_LIMIT, BinancePublicClient
from .candles import SYMBOL

FX_SYMBOL = "USDTMXN"
RETRY_PAUSE_SECONDS = 1.0
_MINUTE_MS = 60_000
# Una operación puede venir fechada ligeramente después de `serverTime` (relojes internos
# del exchange); más allá de esto el dato es incoherente.
SKEW_TOLERANCE_MS = 1_000
# Un minuto ausente más joven que esto puede publicarse tarde: no es aún un hueco real.
RECENT_HOLE_MS = 5 * _MINUTE_MS
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


class EarlyCloseCandle(DataUnavailable):
    """Vela de 1 min cerrada antes de su minuto. Reintentar no la corrige: quien la reciba
    (FEAT-035) debe escalarla."""

    def __init__(self, open_utc: datetime):
        super().__init__(f"vela de 1 min con cierre anticipado: {open_utc.isoformat()}")
        self.open_utc = open_utc


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _transient(exc: BaseException | None) -> bool:
    if isinstance(exc, urllib.error.HTTPError):  # antes que URLError, su clase base
        return exc.code >= 500  # 429/418: límite de peticiones, insistir lo agrava
    return isinstance(exc, (urllib.error.URLError, http.client.HTTPException,
                            ConnectionError, TimeoutError))


def _timestamp_ms(value) -> int:
    if type(value) is not int or value <= 0:
        raise DataUnavailable(f"marca de tiempo inválida: {value!r}")
    return value


def _from_ms(ms: int) -> datetime:
    return _EPOCH + timedelta(milliseconds=ms)


def _to_ms(ts: datetime) -> int:
    return (ts - _EPOCH) // timedelta(milliseconds=1)


def _decimal(value, name: str) -> Decimal:
    if not isinstance(value, str):  # nunca a través de float
        raise DataUnavailable(f"{name}: se esperaba un número como cadena: {value!r}")
    return positive(Decimal(value), name)


class PublicMarketSources:
    def __init__(self, client: BinancePublicClient | None = None,
                 clock: Callable[[], datetime] = _utc_now,
                 sleep: Callable[[float], None] = time.sleep):
        self._client = client or BinancePublicClient()
        self._clock = clock
        self._sleep = sleep

    def _read(self, path: str, params: dict | None = None) -> object:
        try:
            return self._client._get(path, params)
        except Exception as exc:
            if not _transient(exc.__cause__):
                raise
        self._sleep(RETRY_PAUSE_SECONDS)
        return self._client._get(path, params)

    def _quote(self, symbol: str) -> Quote:
        """Última operación. Su antigüedad se mide con relojes del exchange (`serverTime` menos
        hora de la operación) y se resta al instante local previo a la petición: así la
        antigüedad máxima se aplica al precio mismo aunque el reloj local esté desfasado."""
        try:
            requested = self._clock()
            rows = self._read("/api/v3/trades", {"symbol": symbol, "limit": 1})
            if not isinstance(rows, list) or len(rows) != 1:
                raise DataUnavailable(f"respuesta de /trades inesperada: {rows!r}")
            value = _decimal(rows[0]["price"], symbol)
            traded = _timestamp_ms(rows[0]["time"])
            # Se lee después de la operación: la latencia solo puede envejecer el dato.
            age = _timestamp_ms(self._read("/api/v3/time")["serverTime"]) - traded
            if age < -SKEW_TOLERANCE_MS:
                raise DataUnavailable(f"{symbol}: operación posterior a la hora del exchange")
            return Quote(value, requested - timedelta(milliseconds=max(age, 0)))
        except DataUnavailable:
            raise
        except Exception as exc:
            raise DataUnavailable(f"{symbol}: {type(exc).__name__}: {exc}") from exc

    def price_btc_usdt(self) -> Quote:
        return self._quote(SYMBOL)

    def fx_usdt_mxn(self) -> Quote:
        return self._quote(FX_SYMBOL)

    def fx_usdt_mxn_at(self, operation_utc: datetime) -> Quote:
        """Cierre de la vela de 1 min USDTMXN de la hora de la operación; si no tuvo
        operaciones, el de la anterior más reciente que sí, abierta a no más de 5 min de la
        operación (REQ-G-P02). `Quote.timestamp_utc` es la apertura de la vela usada. La vela
        de la operación debe estar cerrada (regla de `closed_candles`)."""
        try:
            if operation_utc.tzinfo is None:
                raise DataUnavailable("tipo de cambio: operación sin zona horaria")
            server_ms = _timestamp_ms(self._read("/api/v3/time")["serverTime"])
            now_ms = min(server_ms, _to_ms(self._clock()))
            operation = _to_ms(operation_utc)
            minute = operation // _MINUTE_MS * _MINUTE_MS
            if minute + _MINUTE_MS > now_ms:
                raise DataUnavailable("tipo de cambio: la vela de la operación no ha cerrado")
            oldest = operation - MAX_AGE // timedelta(milliseconds=1)
            start = -(-oldest // _MINUTE_MS) * _MINUTE_MS
            page = self._read("/api/v3/klines", {
                "symbol": FX_SYMBOL, "interval": "1m", "startTime": start,
                "endTime": minute, "limit": KLINES_LIMIT})
            if not isinstance(page, list):
                raise DataUnavailable(f"respuesta de /klines inesperada: {page!r}")
            expected = minute
            for row in reversed(page):
                # Un minuto ausente no equivale a un minuto sin operaciones.
                if _timestamp_ms(row[0]) != expected or expected < start:
                    raise DataUnavailable(f"tipo de cambio: velas incompletas en {expected}")
                if type(row[6]) is not int or row[6] > expected + _MINUTE_MS - 1:
                    raise DataUnavailable(f"vela mal formada: {expected}")
                if row[6] < expected + _MINUTE_MS - 1:
                    raise EarlyCloseCandle(_from_ms(expected))
                trades = row[8]
                if type(trades) is not int or trades < 0:
                    raise DataUnavailable(f"vela: número de operaciones inválido: {trades!r}")
                if trades:
                    return Quote(_decimal(row[4], FX_SYMBOL), _from_ms(expected))
                expected -= _MINUTE_MS
            raise DataUnavailable("tipo de cambio: sin operaciones en los 5 min previos")
        except DataUnavailable:
            raise
        except Exception as exc:
            raise DataUnavailable(f"tipo de cambio: {type(exc).__name__}: {exc}") from exc

    def instrument_filters(self) -> Filters:
        try:
            requested = self._clock()
            data = self._read("/api/v3/exchangeInfo", {"symbol": SYMBOL})
            symbols = data["symbols"]
            if len(symbols) != 1 or symbols[0]["symbol"] != SYMBOL:
                raise DataUnavailable("exchangeInfo: símbolo inesperado")
            by_type: dict = {}
            for f in symbols[0]["filters"]:
                if f["filterType"] in by_type:
                    raise DataUnavailable(f"exchangeInfo: filtro repetido {f['filterType']}")
                by_type[f["filterType"]] = f
            lot = by_type["LOT_SIZE"]
            # Si Binance publica ambos filtros de nocional, rige el más estricto.
            notionals = [_decimal(by_type[t]["minNotional"], "minNotional")
                         for t in ("MIN_NOTIONAL", "NOTIONAL") if t in by_type]
            if not notionals:
                raise DataUnavailable("exchangeInfo: sin MIN_NOTIONAL ni NOTIONAL")
            return Filters(_decimal(lot["stepSize"], "stepSize"), _decimal(lot["minQty"], "minQty"),
                           max(notionals), requested)
        except DataUnavailable:
            raise
        except Exception as exc:
            raise DataUnavailable(f"filtros: {type(exc).__name__}: {exc}") from exc

    def closed_candles(self, since_utc: datetime) -> list[Candle]:
        """Velas de 1 min CERRADAS de BTC/USDT, ascendentes, desde la que contiene
        `since_utc` (inclusive). Pasar la apertura de la última vela procesada la repite
        (el exchange la ignora). Los huecos antiguos quedan como huecos; ante un hueco
        reciente se entrega solo lo anterior, para que la marca de proceso no salte un minuto
        publicado tarde. Todo o nada: si una página falla no se entrega ninguna."""
        try:
            if since_utc.tzinfo is None:
                raise DataUnavailable("velas: 'desde' sin zona horaria")
            server = self._read("/api/v3/time")
            # La menor de ambas horas: cerrada para el exchange y para `process_candle`.
            now = self._clock()
            server_ms = _timestamp_ms(server["serverTime"])
            now_ms = min(server_ms, _to_ms(now))
            if _to_ms(since_utc) > max(server_ms, _to_ms(now)):
                raise DataUnavailable(f"velas: 'desde' en el futuro: {since_utc.isoformat()}")
            end = now_ms // _MINUTE_MS * _MINUTE_MS - _MINUTE_MS
            cursor = _to_ms(since_utc) // _MINUTE_MS * _MINUTE_MS
            out: list[Candle] = []
            cut: int | None = None  # velas entregables antes del primer hueco reciente
            while cursor <= end:
                page = self._read("/api/v3/klines", {
                    "symbol": SYMBOL, "interval": "1m", "startTime": cursor,
                    "endTime": end, "limit": KLINES_LIMIT})
                if not isinstance(page, list):
                    raise DataUnavailable(f"respuesta de /klines inesperada: {page!r}")
                for row in page:
                    opened = _timestamp_ms(row[0])
                    closed = row[6]
                    if (opened < cursor or opened % _MINUTE_MS or type(closed) is not int
                            or closed > opened + _MINUTE_MS - 1):
                        raise DataUnavailable(f"vela desordenada o mal formada: {opened}")
                    if opened > end:
                        raise DataUnavailable(f"vela sin cerrar o posterior a lo pedido: {opened}")
                    if closed < opened + _MINUTE_MS - 1:
                        raise EarlyCloseCandle(_from_ms(opened))
                    # `opened` es el cierre del minuto ausente más reciente del hueco.
                    # El resto se sigue validando: un dato malo nunca queda oculto por el corte.
                    if cut is None and opened > cursor and now_ms - opened < RECENT_HOLE_MS:
                        cut = len(out)
                    candle = Candle(_from_ms(opened), *(_decimal(v, "vela") for v in row[1:5]))
                    check_candle(candle, now)
                    out.append(candle)
                    cursor = opened + _MINUTE_MS
                if len(page) < KLINES_LIMIT:  # página corta = no hay más datos
                    break
            return out[:cut]
        except DataUnavailable:
            raise
        except Exception as exc:
            raise DataUnavailable(f"velas: {type(exc).__name__}: {exc}") from exc
