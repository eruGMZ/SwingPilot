"""Medición de frecuencia de USDTMXN (FEAT-040; DEC-055, REQ-G-P18). SOLO LECTURA.

Mide DOS rutas, cada una con su propia muestra, intervalos, antigüedad y límite:
  (i)  `fiscal_kline`: `PublicMarketSources.fx_usdt_mxn_at` (ruta del libro fiscal, fiscal/ledger.py:
       vela de 1 min o la anterior con operaciones). Límite: `paper.market.MAX_AGE`.
  (ii) `risk_gate_trades`: `PublicMarketSources.fx_usdt_mxn` (última operación vía /trades; es la que
       lee la compuerta de riesgo: paper/account.py -> paper.market.read_fx -> risk/manager.py).
       Límite: `RiskConfig.fx_max_age`.
Solo REPORTA frente a esos límites (leídos, jamás modificados) y no decide qué hacer si se incumplen
(decisión D3 del propietario). Todo fallo se cuenta como fallo; nunca se inventa un valor. Solo GET
públicos sin firma ni credenciales. Este módulo no abre red: el transporte real lo construye solo
`scripts/fx_frequency.py` tras `--allow-network`.
"""
from __future__ import annotations

import json
import math
import statistics
import urllib.error
import urllib.parse
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Callable

from swingpilot.paper.market import MAX_AGE
from swingpilot.risk.account import DataUnavailable
from swingpilot.risk.manager import RiskConfig

from .binance_public import _ALLOWED_PATHS, DEFAULT_BASE_URL, PublicApiError
from .public_sources import FX_SYMBOL, EarlyCloseCandle

TOOL_VERSION = "2.1.0"
REPORT_SCHEMA = "swingpilot.fx_frequency_report/3"
SOURCE_ID = "binance-public-spot:" + FX_SYMBOL
ENDPOINTS = ("/api/v3/time", "/api/v3/klines", "/api/v3/trades")  # solo GET
GET_PER_POLL = "≈4 GET: fiscal_kline (/time + /klines) y risk_gate_trades (/trades + /time); reintentos aparte"
MIN_POLL_S, MAX_POLL_S = 10.0, 60.0
DEFAULT_POLL_S = 15.0
DEFAULT_SAMPLES, HARD_MAX_SAMPLES = 120, 1000
DEFAULT_DURATION_S, HARD_MAX_DURATION_S = 1800.0, 86_400.0
DEFAULT_MAX_REQUESTS, HARD_MAX_REQUESTS = 800, 2000
HTTP_TIMEOUT_S = 10.0
_MINUTE = timedelta(minutes=1)
_STOP_CODES = (429, 418, 403)  # límite de peticiones o bloqueo: se detiene (fail-closed)
PATH_KLINE, PATH_FALLBACK, PATH_TRADE = "kline_1m", "previous_kline_fallback", "last_trade"
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)

NOTES = {
    "receipt_age_bias": "age_at_receipt_s de la ruta de vela incluye 60-120 s de sesgo: la fuente es la APERTURA de una "
                        "vela de 1 min y la operación pedida es el minuto cerrado anterior; lo que acota producción "
                        "es age_vs_operation_s.",
    "granularity": "fiscal_kline: la hora de la fuente es la apertura de una vela de 1 min, los intervalos son múltiplos "
                   "de 60 s. risk_gate_trades: hora de la última operación (ms).",
    "unobserved_gaps": "un intervalo que cruza muestras fallidas por red u otras causas NO se atribuye a la fuente: se "
                       "excluye y se cuenta como unobserved_gap (con su duración). Excepción: un tramo formado SOLO por "
                       "fallos source_stale_no_trades (la fuente no tuvo operaciones en 5 min) sí es de la fuente y se "
                       "registra en source_stale_gaps; un tramo mixto sigue siendo unobserved.",
    "fiscal_staleness_by_construction": "en fiscal_kline fx_usdt_mxn_at rechaza velas de más de MAX_AGE, así que "
                                        "stale_fraction y max_interval_exceeds_limit son 0/False por construcción; la "
                                        "antigüedad real de la fuente aparece como fallos source_stale_no_trades y "
                                        "source_stale_gaps.",
    "exit_code": "la CLI sale 1 si la corrida se detuvo antes de tiempo o alguna ruta no tuvo ninguna muestra válida.",
}


class RequestCapReached(PublicApiError):
    pass


class RateLimited(PublicApiError):
    pass


class DisallowedRequest(PublicApiError):
    """Petición fuera de la lista permitida (ruta, host o esquema): no se envía ni se cuenta."""


# Texto EXACTO de public_sources.fx_usdt_mxn_at cuando no hay operaciones en los 5 min previos
# (dato de la fuente vencido). Una prueba lo fija contra el código fuente de public_sources.
STALE_NO_TRADES_MESSAGE = "tipo de cambio: sin operaciones en los 5 min previos"
KIND_SOURCE_STALE = "source_stale_no_trades"


class GuardedTransport:
    """Cuenta cada GET (reintentos incluidos), impone el tope duro, se bloquea ante 429/418/403 y
    conserva la última respuesta por ruta (para leer la hora exacta de la operación)."""

    def __init__(self, inner: Callable[[str], object], max_requests: int, base_url: str = DEFAULT_BASE_URL,
                 *, endpoints: tuple[str, ...] = ENDPOINTS):
        """`endpoints`: lista permitida de ESTA instancia; solo rutas del cliente público."""
        if not isinstance(endpoints, tuple) or not endpoints or not set(endpoints) <= set(_ALLOWED_PATHS):
            raise ValueError("endpoints fuera de las rutas públicas permitidas")
        self.endpoints = endpoints
        parsed = urllib.parse.urlparse(base_url)
        if parsed.scheme != "https" or not parsed.netloc:
            raise ValueError("base_url debe ser https con host")
        self._scheme, self._netloc = parsed.scheme, parsed.netloc
        if not isinstance(max_requests, int) or not 1 <= max_requests <= HARD_MAX_REQUESTS:
            raise ValueError(f"max_requests fuera de rango 1..{HARD_MAX_REQUESTS}")
        self._inner = inner
        self.max_requests = max_requests
        self.requests = 0
        self.limited_code: int | None = None
        self.cap_hit = False
        self.last: dict[str, object] = {}

    def __call__(self, url: str, *args, **kwargs) -> object:
        u = urllib.parse.urlparse(url)
        if (u.scheme, u.netloc) != (self._scheme, self._netloc) or u.path not in self.endpoints:
            raise DisallowedRequest(f"petición no permitida: {u.scheme}://{u.netloc}{u.path}")  # sin enviar ni contar
        if self.limited_code is not None:
            raise RateLimited(f"bloqueado tras HTTP {self.limited_code}")
        if self.requests >= self.max_requests:
            self.cap_hit = True
            raise RequestCapReached("tope de peticiones alcanzado")
        self.requests += 1
        path = u.path
        self.last.pop(path, None)
        try:
            result = self._inner(url)
        except urllib.error.HTTPError as exc:
            if exc.code in _STOP_CODES:
                self.limited_code = exc.code
            raise
        self.last[path] = result
        return result


def _iso(ts: datetime) -> str:
    return ts.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _parse(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)


def _percentile95(sorted_vals: list[float]) -> float:
    return sorted_vals[max(math.ceil(0.95 * len(sorted_vals)) - 1, 0)]  # rango más próximo


def interval_stats(intervals: list[float]) -> dict:
    if not intervals:
        return {"count": 0, "min_s": None, "median_s": None, "p95_s": None, "max_s": None}
    s = sorted(intervals)
    return {"count": len(s), "min_s": s[0], "median_s": statistics.median(s),
            "p95_s": _percentile95(s), "max_s": s[-1]}


def validate_config(samples: int, duration_s: float, poll_s: float) -> None:
    if not isinstance(samples, int) or isinstance(samples, bool) or not 1 <= samples <= HARD_MAX_SAMPLES:
        raise ValueError(f"samples fuera de rango 1..{HARD_MAX_SAMPLES}")
    if (not isinstance(duration_s, (int, float)) or not math.isfinite(duration_s)
            or not 0 < duration_s <= HARD_MAX_DURATION_S):
        raise ValueError(f"duration_s debe ser finito y estar en (0, {HARD_MAX_DURATION_S:.0f}]")
    if (not isinstance(poll_s, (int, float)) or not math.isfinite(poll_s)
            or not MIN_POLL_S <= poll_s <= MAX_POLL_S):
        raise ValueError(f"poll_s debe estar en [{MIN_POLL_S}, {MAX_POLL_S}]")


class _Path:
    def __init__(self, key: str, label: str, reader: str, limit: timedelta, age_field: str):
        self.key, self.label, self.reader, self.limit, self.age_field = key, label, reader, limit, age_field
        self.samples: list[dict] = []
        self.failures: list[dict] = []
        self.intervals: list[float] = []
        self.gaps: list[dict] = []
        self.last: tuple[datetime, datetime, int] | None = None  # fuente, recepción, índice
        self.failed_since = 0
        self.failed_kinds: list[str] = []
        self.stale_gaps: list[dict] = []

    def fail(self, index: int, at: datetime, kind: str, exc: BaseException) -> None:
        self.failures.append({"index": index, "at_utc": _iso(at),
                              "kind": kind, "message": f"{type(exc).__name__}: {exc}"[:200]})
        self.failed_since += 1
        self.failed_kinds.append(kind)

    def ok(self, index: int, rec: dict, source_ts: datetime, received: datetime) -> None:
        if self.last is not None:
            if source_ts < self.last[0] or received < self.last[1]:
                raise DataUnavailable("el tiempo de la fuente o de recepción retrocede")
        # (se registra solo si no retrocede)
        if self.last is not None and source_ts != self.last[0]:
            span = (source_ts - self.last[0]).total_seconds()
            if self.failed_since:
                gap = {"from_index": self.last[2], "to_index": index,
                       "failed_samples": self.failed_since, "span_s": span}
                if set(self.failed_kinds) == {KIND_SOURCE_STALE}:
                    self.stale_gaps.append(gap)  # solo «sin operaciones»: es de la fuente
                else:
                    self.gaps.append(gap)
            else:
                self.intervals.append(span)
        self.failed_since = 0
        self.failed_kinds = []
        self.last = (source_ts, received, index)
        self.samples.append(rec)

    def report(self) -> dict:
        ok, limit_s = self.samples, self.limit.total_seconds()
        attempted = len(ok) + len(self.failures)
        stats = interval_stats(self.intervals)
        stale = sum(1 for s in ok if s["older_than_limit"])
        spans = [g["span_s"] for g in self.gaps]
        stale_spans = [g["span_s"] for g in self.stale_gaps]
        stale_failures = sum(f["kind"] == KIND_SOURCE_STALE for f in self.failures)
        src_vals = [v for v in (stats["max_s"], max(stale_spans) if stale_spans else None) if v is not None]
        counts: dict[str, int] = {}
        for s in ok:
            counts[s["path"]] = counts.get(s["path"], 0) + 1
        return {
            "label": self.label, "reader": self.reader, "limit_s": limit_s, "stale_age_field": self.age_field,
            "samples": ok, "failures": self.failures,
            "summary": {
                "attempted": attempted, "ok": len(ok), "failed": len(self.failures), "path_counts": counts,
                "inter_update_intervals_s": self.intervals, "interval_stats": stats,
                "unobserved_gaps": len(self.gaps), "unobserved_gap_spans_s": spans,
                "unobserved_gap_max_s": max(spans) if spans else None, "unobserved_gap_details": self.gaps,
                "source_stale_failures": stale_failures, "source_stale_gaps": len(self.stale_gaps),
                "source_stale_gap_spans_s": stale_spans,
                "source_stale_gap_max_s": max(stale_spans) if stale_spans else None,
                "source_stale_gap_details": self.stale_gaps,
                "stale_samples": stale, "stale_fraction": (stale / len(ok)) if ok else None,
                "failed_fraction": (len(self.failures) / attempted) if attempted else None,
            },
            "comparison_to_current_limit": {
                "limit_s": limit_s,
                "max_interval_exceeds_limit": (stats["max_s"] > limit_s) if stats["max_s"] is not None else None,
                "p95_interval_exceeds_limit": (stats["p95_s"] > limit_s) if stats["p95_s"] is not None else None,
                "unobserved_gap_exceeds_limit": (max(spans) > limit_s) if spans else None,
                "source_stale_gap_exceeds_limit": (max(stale_spans) > limit_s) if stale_spans else None,
                "source_exceeds_limit": (max(src_vals) > limit_s) if src_vals else None,
                "source_staleness_visible_only_as_failures": self.key == "fiscal_kline",
                "decision": "NINGUNA: la herramienta solo reporta; si se incumple, decide el propietario (D3)",
            },
        }


def _kind(exc: BaseException, guard: GuardedTransport | None) -> str:
    if guard is not None and guard.limited_code is not None:
        return "rate_limited"
    if guard is not None and guard.cap_hit:
        return "request_cap"
    if isinstance(exc, EarlyCloseCandle):
        return "early_close_candle"
    if isinstance(exc, DataUnavailable) and str(exc) == STALE_NO_TRADES_MESSAGE:
        return KIND_SOURCE_STALE
    if isinstance(exc, DataUnavailable):
        return "data_unavailable"
    return "unexpected"


def _valid_quote(quote) -> tuple[Decimal, datetime]:
    value, ts = getattr(quote, "value", None), getattr(quote, "timestamp_utc", None)
    if not isinstance(value, Decimal) or not value.is_finite() or value <= 0:
        raise DataUnavailable(f"valor no válido: {value!r}")
    if not isinstance(ts, datetime) or ts.tzinfo is None:
        raise DataUnavailable("marca de tiempo de la fuente no válida")
    return value, ts


def _sample_fiscal(sources, p: _Path, i: int, requested: datetime, clock, guard) -> None:
    operation = requested.replace(second=0, microsecond=0) - _MINUTE  # última vela de 1 min ya cerrada
    quote = sources.fx_usdt_mxn_at(operation)
    received = clock()
    value, ts = _valid_quote(quote)
    if ts == operation:
        path = PATH_KLINE
    elif ts < operation:
        path = PATH_FALLBACK
    else:
        raise DataUnavailable("vela de la fuente posterior a la operación pedida")
    if received < requested:
        raise DataUnavailable("recepción anterior a la petición")
    vs_op = (operation - ts).total_seconds()
    rec = {"index": i, "requested_utc": _iso(requested), "received_utc": _iso(received),
           "operation_utc": _iso(operation), "source_time_utc": _iso(ts), "path": path, "price": str(value),
           "age_vs_operation_s": vs_op, "age_at_receipt_s": (received - ts).total_seconds(),
           "older_than_limit": vs_op > p.limit.total_seconds()}
    p.ok(i, rec, ts, received)


def _sample_gate(sources, p: _Path, i: int, requested: datetime, clock, guard) -> None:
    quote = sources.fx_usdt_mxn()
    received = clock()
    value, qts = _valid_quote(quote)
    if guard is not None:
        rows = guard.last.get("/api/v3/trades")
        if not isinstance(rows, list) or len(rows) != 1 or type(rows[0].get("time")) is not int \
                or rows[0]["time"] <= 0:
            raise DataUnavailable("sin respuesta de /trades verificable para fechar la operación")
        source_ts = _EPOCH + timedelta(milliseconds=rows[0]["time"])
    else:
        source_ts = qts
    if received < requested:
        raise DataUnavailable("recepción anterior a la petición")
    age = (received - qts).total_seconds()  # lo que compara la compuerta: ahora - marca de la cotización
    if age < 0:
        raise DataUnavailable("cotización posterior a la recepción local")
    rec = {"index": i, "requested_utc": _iso(requested), "received_utc": _iso(received),
           "source_time_utc": _iso(source_ts), "quote_timestamp_utc": _iso(qts), "path": PATH_TRADE,
           "price": str(value), "age_at_receipt_s": age, "older_than_limit": age > p.limit.total_seconds()}
    p.ok(i, rec, source_ts, received)


def measure(sources, *, guard: GuardedTransport | None, clock: Callable[[], datetime],
            sleep: Callable[[float], None], samples: int = DEFAULT_SAMPLES,
            duration_s: float = DEFAULT_DURATION_S, poll_s: float = DEFAULT_POLL_S,
            base_url: str = DEFAULT_BASE_URL) -> dict:
    """Ejecuta el muestreo (ambas rutas por sondeo) con `sources`, reloj y sleep inyectados. Ante
    Ctrl-C devuelve el informe parcial (stop_reason=interrupted); ante otra excepción la relanza con
    `partial_report` adjunto."""
    validate_config(samples, duration_s, poll_s)
    fiscal = _Path("fiscal_kline", "ruta del libro fiscal", "PublicMarketSources.fx_usdt_mxn_at",
                   MAX_AGE, "age_vs_operation_s")
    gate = _Path("risk_gate_trades", "ruta de la compuerta de riesgo", "PublicMarketSources.fx_usdt_mxn",
                 RiskConfig().fx_max_age, "age_at_receipt_s")
    paths = (fiscal, gate)
    start = clock()
    deadline = start + timedelta(seconds=duration_s)
    stop_reason = "samples_reached"
    pending: BaseException | None = None

    def build() -> dict:
        end = clock()
        reps = {p.key: p.report() for p in paths}
        return {
            "schema": REPORT_SCHEMA, "tool_version": TOOL_VERSION,
            "run": {"start_utc": _iso(start), "end_utc": _iso(end), "stop_reason": stop_reason},
            "config": {"samples": samples, "duration_s": duration_s, "poll_interval_s": poll_s},
            "source": {"id": SOURCE_ID, "base_url": base_url, "endpoints": list(ENDPOINTS),
                       "method": "GET", "auth": "none"},
            "requests": {"made": guard.requests if guard else None, "cap": guard.max_requests if guard else None,
                         "per_poll": GET_PER_POLL},
            "limits": {"fiscal_kline_max_age_s": fiscal.limit.total_seconds(),
                       "risk_gate_fx_max_age_s": gate.limit.total_seconds(),
                       "read_fx_max_age_s": MAX_AGE.total_seconds(),
                       "limits_differ": len({fiscal.limit, gate.limit, MAX_AGE}) > 1,
                       "source_of_limits": "paper.market.MAX_AGE (también límite de read_fx en la ruta de la compuerta) y RiskConfig().fx_max_age (solo lectura)"},
            "notes": NOTES, "paths": reps,
        }

    try:
        for i in range(samples):
            requested = clock()
            if i and requested >= deadline:
                stop_reason = "duration_reached"
                break
            for p, fn, call in ((fiscal, _sample_fiscal, sources), (gate, _sample_gate, sources)):
                try:
                    fn(call, p, i, requested, clock, guard)
                except Exception as exc:  # fail-closed: se cuenta, nunca se sustituye por un valor
                    kind = _kind(exc, guard)
                    p.fail(i, clock(), kind, exc)
                    if kind in ("rate_limited", "request_cap"):
                        stop_reason = kind
                        break
            if stop_reason in ("rate_limited", "request_cap"):
                break
            if i + 1 < samples:
                sleep(poll_s)
    except KeyboardInterrupt:
        stop_reason = "interrupted"
    except BaseException as exc:  # error propio: informe parcial adjunto
        stop_reason = f"aborted:{type(exc).__name__}"
        pending = exc
    report = build()
    if pending is not None:
        pending.partial_report = report  # type: ignore[attr-defined]
        raise pending
    return report


def write_report(report: dict, out_dir: Path) -> Path:
    """Escribe solo `fx_frequency_<inicio>.json` dentro de `out_dir`; nunca sobrescribe."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=False, exist_ok=True)
    stamp = report["run"]["start_utc"].replace("-", "").replace(":", "").replace(".", "")
    path = out_dir / f"fx_frequency_{stamp}.json"
    data = json.dumps(report, indent=2, allow_nan=False, sort_keys=True)
    with open(path, "x", encoding="utf-8") as fh:
        fh.write(data + "\n")
    return path
