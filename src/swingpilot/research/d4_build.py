"""D4: construcción de la snapshot de desarrollo con reintentos HTTP opt-in y diagnóstico operativo aislado
(DEC-026; CR-023 §C.1; DEC-013).

Capa EXCLUSIVA de D4. No modifica `BinancePublicClient`, su transporte por defecto, la reconexión LIVE ni las rutas
de snapshots de evaluación: el reintento solo existe si quien llama construye explícitamente un
`D4RetryTransport` y lo inyecta en el cliente.

Política (DEC-026):
- Máximo 3 intentos totales por petición transitoria; espera de 1 s y luego 2 s. Sin reinicio automático de la
  construcción completa: agotados los reintentos, la construcción completa se cancela (el rollback y el sellado de
  `build_snapshot` no cambian).
- Solo se reintentan fallos explícitamente clasificados como transitorios (red/timeout, HTTP 500/502/503/504).
  Nunca: HTTP 429/418, permisos (401/403/451), otros 4xx, TLS, corrupción (JSON/UTF-8), integridad, fechas, límites
  ni ningún error no clasificado.
- Diagnóstico: líneas JSON bajo `var/diagnostics/` con campos de una lista cerrada; sin credenciales, cabeceras,
  cuerpos de respuesta, URL completas ni variables de entorno. Nunca dentro de snapshots, manifiestos, resultados
  experimentales ni entradas del motor de investigación. No es un estado ABORTED contractual ni un evento del registro.
"""
from __future__ import annotations

import json
import os
import socket
import ssl
import sys
import time
import urllib.error
import urllib.parse
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Sequence

from swingpilot.market_data.binance_public import (DEFAULT_BASE_URL, BinancePublicClient, PublicApiError,
                                                   _urllib_transport)

from .c3_policy import C3Authorization
from .snapshot import SNAPSHOT_INTERVALS, SnapshotError, build_snapshot, valid_snapshot_id

D_DEV = "2026-11-01"                 # 2026-11-01T00:00:00Z exclusivo (DEC-026)
MAX_ATTEMPTS = 3
BACKOFF_SECONDS = (1.0, 2.0)         # tras el intento 1 y tras el intento 2
TRANSIENT_HTTP = frozenset({500, 502, 503, 504})
RATE_LIMIT_HTTP = frozenset({429, 418})
PERMISSION_HTTP = frozenset({401, 403, 451})

TRANSIENT_NETWORK = "TRANSIENT_NETWORK"
TRANSIENT_HTTP_5XX = "TRANSIENT_HTTP"
RATE_LIMITED = "RATE_LIMITED"
PERMISSION = "PERMISSION"
PERMANENT_HTTP = "PERMANENT_HTTP"
TLS_ERROR = "TLS_ERROR"
CORRUPTION = "CORRUPTION"
UNCLASSIFIED = "UNCLASSIFIED"
RETRIES_EXHAUSTED = "RETRIES_EXHAUSTED"
BUILD_REJECTED = "BUILD_REJECTED"
SEALING_ERROR = "SEALING_ERROR"
INTERRUPTED = "INTERRUPTED"
_TRANSIENT_CLASSES = frozenset({TRANSIENT_NETWORK, TRANSIENT_HTTP_5XX})
CLASSIFICATIONS = frozenset({TRANSIENT_NETWORK, TRANSIENT_HTTP_5XX, RATE_LIMITED, PERMISSION, PERMANENT_HTTP,
                             TLS_ERROR, CORRUPTION, UNCLASSIFIED, RETRIES_EXHAUSTED, BUILD_REJECTED,
                             SEALING_ERROR, INTERRUPTED})
EXIT_OK, EXIT_BUILD_FAILED, EXIT_REFUSED, EXIT_INTERRUPTED = 0, 1, 2, 130


class D4TransportError(PublicApiError):
    """Fallo de una petición ya clasificado. Su mensaje no contiene URL, cabeceras ni cuerpos."""

    def __init__(self, classification: str, http_status: int | None, attempts: int):
        self.classification = classification
        self.http_status = http_status
        self.attempts = attempts
        super().__init__(f"D4 {classification} status={http_status} attempts={attempts}")


def classify(exc: BaseException) -> tuple[str, int | None]:
    """Clasificación cerrada de una excepción de transporte → (clase, estado HTTP o None)."""
    if isinstance(exc, urllib.error.HTTPError):
        code = int(exc.code)
        if code in RATE_LIMIT_HTTP:
            return RATE_LIMITED, code
        if code in PERMISSION_HTTP:
            return PERMISSION, code
        if code in TRANSIENT_HTTP:
            return TRANSIENT_HTTP_5XX, code
        return PERMANENT_HTTP, code
    if isinstance(exc, (json.JSONDecodeError, UnicodeDecodeError)):
        return CORRUPTION, None
    if isinstance(exc, ssl.SSLError) or (isinstance(exc, urllib.error.URLError)
                                         and isinstance(exc.reason, ssl.SSLError)):
        return TLS_ERROR, None
    if isinstance(exc, (urllib.error.URLError, TimeoutError, socket.timeout, ConnectionError)):
        return TRANSIENT_NETWORK, None
    return UNCLASSIFIED, None


def stage_from_url(url: str) -> str:
    """Etapa de una petición sin conservar la URL: `server_time` o `klines:<intervalo>` (lista cerrada)."""
    try:
        parsed = urllib.parse.urlparse(url)
        if parsed.path == "/api/v3/time":
            return "server_time"
        if parsed.path == "/api/v3/klines":
            iv = urllib.parse.parse_qs(parsed.query).get("interval", [""])[0]
            return f"klines:{iv}" if iv in SNAPSHOT_INTERVALS else "klines"
    except Exception:
        pass
    return "request"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class DiagnosticsRecorder:
    """Diagnóstico operativo aislado: JSON Lines con campos de lista cerrada, en `diagnostics_dir/<run_id>.jsonl`.
    Rechaza ubicaciones dentro de las raíces prohibidas (snapshots, manifiestos, investigación). Un fallo de escritura
    no altera el resultado de la construcción."""
    FIELDS = ("run_id", "snapshot_id", "d_dev", "timestamp_utc", "event", "stage", "attempt", "classification",
              "http_status", "elapsed_ms", "exit_code", "interval", "error_type", "root_error_type", "reason_code")

    def __init__(self, diagnostics_dir: Path, run_id: str, snapshot_id: str, d_dev: str, *,
                 forbidden_roots: Sequence[Path] = (), clock: Callable[[], float] = time.monotonic,
                 timestamp: Callable[[], str] = _utc_now_iso):
        if not valid_snapshot_id(snapshot_id):
            raise SnapshotError(f"identificador de snapshot no válido: {snapshot_id!r}")
        directory = Path(diagnostics_dir).resolve()
        for root in forbidden_roots:
            r = Path(root).resolve()
            if directory == r or r in directory.parents:
                raise SnapshotError("el diagnóstico no puede residir dentro de snapshots, manifiestos ni investigación")
        self.path = directory / f"{run_id}.jsonl"
        self._directory = directory
        self.run_id, self.snapshot_id, self.d_dev = run_id, snapshot_id, d_dev
        self._clock, self._timestamp, self._t0 = clock, timestamp, clock()
        self.write_errors = 0
        self.last_request_stage: str | None = None      # solo para derivar `interval` (D4-OBS-FIX); nunca se escribe tal cual

    def record(self, event: str, *, stage: str, attempt: int | None = None, classification: str | None = None,
               http_status: int | None = None, exit_code: int | None = None, interval: str | None = None,
               error_type: str | None = None, root_error_type: str | None = None,
               reason_code: str | None = None) -> None:
        if classification is not None and classification not in CLASSIFICATIONS:
            classification = UNCLASSIFIED
        row = {"run_id": self.run_id, "snapshot_id": self.snapshot_id, "d_dev": self.d_dev,
               "timestamp_utc": self._timestamp(), "event": event, "stage": stage, "attempt": attempt,
               "classification": classification, "http_status": http_status,
               "elapsed_ms": int((self._clock() - self._t0) * 1000), "exit_code": exit_code,
               "interval": interval, "error_type": error_type, "root_error_type": root_error_type,
               "reason_code": reason_code}
        try:
            self._directory.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({k: row[k] for k in self.FIELDS}, sort_keys=False) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
        except OSError:
            self.write_errors += 1


class D4RetryTransport:
    """Transporte opt-in con reintentos acotados. Envuelve un transporte `url -> JSON`; no reinicia nada fuera de la
    petición individual (la paginación se recupera porque cada página es una petición)."""

    def __init__(self, inner: Callable, *, recorder: DiagnosticsRecorder | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        if not callable(inner):
            raise TypeError("D4RetryTransport requiere un transporte invocable")
        self._inner, self._recorder, self._sleep = inner, recorder, sleep

    def __call__(self, url: str, *args, **kwargs) -> object:
        stage = stage_from_url(url)
        if self._recorder:
            self._recorder.last_request_stage = stage
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                return self._inner(url, *args, **kwargs)
            except D4TransportError:
                raise
            except Exception as exc:
                cls, status = classify(exc)
                if self._recorder:
                    self._recorder.record("ATTEMPT_FAILED", stage=stage, attempt=attempt, classification=cls,
                                          http_status=status)
                if cls not in _TRANSIENT_CLASSES:
                    raise D4TransportError(cls, status, attempt) from exc
                if attempt == MAX_ATTEMPTS:
                    raise D4TransportError(RETRIES_EXHAUSTED, status, attempt) from exc
                self._sleep(BACKOFF_SECONDS[attempt - 1])
        raise AssertionError("inalcanzable")  # pragma: no cover


UNKNOWN = "UNKNOWN"


def _allowed_types() -> tuple:
    from swingpilot.market_data.candles import CandleError
    from .snapshot import SealingError
    return (D4TransportError, SealingError, SnapshotError, PublicApiError, CandleError, urllib.error.HTTPError,
            urllib.error.URLError, ssl.SSLError, json.JSONDecodeError, UnicodeDecodeError, KeyboardInterrupt,
            FileNotFoundError, PermissionError, FileExistsError, OSError, TimeoutError, ConnectionError, KeyError,
            TypeError, ValueError, ArithmeticError, AssertionError, MemoryError, RuntimeError)


def safe_type_name(exc: BaseException) -> str:
    """Nombre del tipo permitido más cercano en el MRO (lista cerrada); UNKNOWN si no hay ninguno. Sin texto."""
    allowed = _allowed_types()
    for t in type(exc).__mro__:
        if t in allowed:
            return t.__name__
    return UNKNOWN


def _root(exc: BaseException) -> BaseException:
    seen = 0
    while exc.__cause__ is not None and seen < 20:
        exc, seen = exc.__cause__, seen + 1
    return exc


def _origin(exc: BaseException) -> tuple[str, str] | None:
    """(módulo, función) del frame más interno de SwingPilot en el traceback, excepto este módulo."""
    found, tb = None, exc.__traceback__
    mark = os.sep + "swingpilot" + os.sep
    while tb is not None:
        code = tb.tb_frame.f_code
        stem = Path(code.co_filename).stem
        if mark in code.co_filename and stem != "d4_build":
            found = (stem, code.co_name)
        tb = tb.tb_next
    return found


_PROVIDER_MODULES = frozenset({"evaluation_snapshot", "experiments", "prereg_store"})
_ORIGIN_RULES = {   # (módulo, función) → (etapa, reason_code, aplica_intervalo)
    ("binance_public", "server_time_ms"): ("server_time", "INVALID_SERVER_TIME", False),
    ("binance_public", "klines_page"): ("download", "UNEXPECTED_KLINES_RESPONSE", True),
    ("binance_public", "klines_range"): ("download", "KLINES_RANGE_INVALID_OR_INCOMPLETE", True),
    ("binance_public", "_get"): ("download", "CLIENT_REQUEST_REJECTED", True),
    ("candles", "candle_from_rest_row"): ("download", "CANDLE_CONVERSION_ERROR", True),
    ("candles", "__post_init__"): ("download", "CANDLE_CONVERSION_ERROR", True),
    ("candles", "closed_only"): ("prepare", "CANDLE_FILTER_ERROR", False),
    ("snapshot", "check_reserved_windows"): ("prepare", "RESERVED_WINDOW_OVERLAP", False),
    ("snapshot", "to_grid_frame"): ("prepare", "GRID_CONSTRUCTION_ERROR", False),
    ("snapshot", "canonical_content_digest"): ("prepare", "CANONICAL_DIGEST_ERROR", False),
    ("snapshot", "_pack_number"): ("prepare", "CANONICAL_DIGEST_ERROR", False),
    ("snapshot", "_pack_timestamp"): ("prepare", "CANONICAL_DIGEST_ERROR", False),
    ("snapshot", "compute_train_end"): ("prepare", "TRAIN_VALIDATION_CUT_ERROR", False),
    ("snapshot", "parse_d_dev"): ("preflight", "INVALID_D_DEV", False),
    ("snapshot", "_date_ms"): ("preflight", "INVALID_D_DEV", False),
    ("snapshot", "_download_and_prepare"): ("prepare", "DOWNLOAD_PREPARE_CHECK_FAILED", False),
    ("snapshot", "check_sealing_supported"): ("seal", "SEALING_FAILURE", False),
    ("snapshot", "enforce_sealing"): ("seal", "SEALING_FAILURE", False),
    ("snapshot", "sealing_lock"): ("seal", "SEALING_FAILURE", False),
    ("snapshot", "sha256_file"): ("write", "WRITE_ERROR", False),
}


def classify_failure(exc: BaseException, last_request_stage: str | None = None) -> dict:
    """Etapa, intervalo, tipos y reason_code de un fallo, SOLO por tipo y estructura (nunca por texto).
    Cualquier causa no reconocible fiablemente queda como UNKNOWN."""
    root = _root(exc)
    out = {"stage": UNKNOWN, "interval": None, "error_type": safe_type_name(exc),
           "root_error_type": safe_type_name(root), "reason_code": UNKNOWN}
    top, ro = _origin(exc), _origin(root)
    if top == ("snapshot", "build_snapshot") and isinstance(exc, SnapshotError) and exc.__cause__ is not None:
        out.update(stage="reserved_windows", reason_code="RESERVED_WINDOW_SOURCE_FAILURE")   # único `from exc` ahí
        return out
    rule = None
    if ro is not None:
        if ro[0] in _PROVIDER_MODULES:
            rule = ("reserved_windows", "RESERVED_WINDOW_SOURCE_FAILURE", False)
        elif ro == ("snapshot", "build_snapshot"):
            rule = (("preflight", "BUILD_PRECHECK_FAILED", False) if isinstance(root, SnapshotError) else
                    ("write", "WRITE_ERROR", False) if isinstance(root, OSError) else None)
        else:
            rule = _ORIGIN_RULES.get(ro)
    if rule is None and top == ("snapshot", "_download_and_prepare") and exc.__cause__ is not None:
        out["stage"] = "download"           # envoltorio de la descarga por intervalo; la causa raíz no es reconocible
        rule = None
    if rule is not None:
        out["stage"], out["reason_code"] = rule[0], rule[1]
        if rule[2] and last_request_stage and last_request_stage.startswith("klines:"):
            out["interval"] = last_request_stage.split(":", 1)[1]
    elif out["stage"] == "download" and last_request_stage and last_request_stage.startswith("klines:"):
        out["interval"] = last_request_stage.split(":", 1)[1]
    return out


def _stderr_summary(run_id: str, cls: str, info: dict, exit_code: int) -> None:
    """Resumen saneado de una línea: solo campos de lista cerrada; nunca mensajes, URL ni datos."""
    parts = [f"{k}={info.get(k) or '-'}" for k in ("stage", "interval", "reason_code", "error_type", "root_error_type")]
    print(f"D4 BUILD_FAILED run_id={run_id} class={cls} " + " ".join(parts) + f" exit_code={exit_code}", file=sys.stderr)


def _find_transport_error(exc: BaseException) -> D4TransportError | None:
    seen = 0
    while exc is not None and seen < 20:
        if isinstance(exc, D4TransportError):
            return exc
        exc, seen = exc.__cause__ or exc.__context__, seen + 1
    return None


def run_d4_build(*, snapshot_id: str, data_root: Path, manifest_dir: Path, diagnostics_dir: Path,
                 inner_transport: Callable, reserved_windows_source: Callable, d_dev: str = D_DEV,
                 base_url: str = DEFAULT_BASE_URL, forbidden_roots: Sequence[Path] | None = None,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic,
                 run_id: str | None = None, now=lambda: datetime.now(timezone.utc),
                 c3_authorization: C3Authorization | None = None) -> int:
    """Construye la snapshot de desarrollo con reintentos D4 y diagnóstico. Devuelve el código de salida."""
    run_id = run_id or f"D4-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:8]}"
    forbidden = [data_root, manifest_dir] if forbidden_roots is None else list(forbidden_roots)
    rec = DiagnosticsRecorder(diagnostics_dir, run_id, snapshot_id, d_dev, forbidden_roots=forbidden, clock=clock)
    client = BinancePublicClient(base_url, transport=D4RetryTransport(inner_transport, recorder=rec, sleep=sleep))
    rec.record("BUILD_START", stage="build")
    try:
        build_snapshot(client, snapshot_id, data_root, manifest_dir, d_dev=d_dev, reserved_windows=[],
                       reserved_windows_source=reserved_windows_source, now=now,
                       c3_authorization=c3_authorization)
    except KeyboardInterrupt:
        rec.record("BUILD_FAILED", stage="build", classification=INTERRUPTED, exit_code=EXIT_INTERRUPTED)
        raise
    except Exception as exc:
        terr = _find_transport_error(exc)
        if terr is not None:
            cls, status = terr.classification, terr.http_status
            info = {"stage": "download", "interval": None, "error_type": safe_type_name(terr),
                    "root_error_type": safe_type_name(_root(terr)), "reason_code": terr.classification}
        else:
            from .snapshot import SealingError
            cls = SEALING_ERROR if isinstance(exc, SealingError) else BUILD_REJECTED
            status = None
            info = classify_failure(exc, rec.last_request_stage)
        rec.record("BUILD_FAILED", stage=info["stage"], classification=cls, http_status=status, exit_code=EXIT_BUILD_FAILED,
                   interval=info["interval"], error_type=info["error_type"], root_error_type=info["root_error_type"],
                   reason_code=info["reason_code"])
        _stderr_summary(run_id, cls, info, EXIT_BUILD_FAILED)
        return EXIT_BUILD_FAILED
    rec.record("BUILD_OK", stage="build", exit_code=EXIT_OK)
    return EXIT_OK


def main(argv=None) -> int:
    """Punto de entrada de la descarga real de D4. BLOQUEADO: exige `--confirm` y una referencia de autorización
    explícita del propietario. El aislamiento de credenciales es procedimental (`env -i`, ver
    implementation/d4_execution_procedure.md): el módulo no lee el entorno. No lo ejecuta ninguna prueba."""
    import argparse
    p = argparse.ArgumentParser(prog="python -m swingpilot.research.d4_build")
    p.add_argument("--id", required=True)
    p.add_argument("--confirm", action="store_true")
    p.add_argument("--authorization-ref", default="", dest="auth_ref",
                   help="referencia a la autorización explícita del propietario (D, hoy BLOQUEADA)")
    a = p.parse_args(argv)
    if not a.confirm or not a.auth_ref.strip():
        print("D4 real: se requiere --confirm y --authorization-ref (autorización D del propietario)", file=sys.stderr)
        return EXIT_REFUSED
    from . import cli
    diag = cli.REPO / "var" / "diagnostics" / "d4"
    windows = cli.reserved_windows_provider()                       # fuente autoritativa; antes de cualquier descarga
    forbidden = [cli.DATA_ROOT, cli.MANIFEST_DIR, cli.REPO / "research"]
    return run_d4_build(snapshot_id=a.id, data_root=cli.DATA_ROOT, manifest_dir=cli.MANIFEST_DIR, diagnostics_dir=diag,
                        inner_transport=_urllib_transport, reserved_windows_source=lambda: windows,
                        forbidden_roots=forbidden,
                        c3_authorization=C3Authorization(a.auth_ref))   # E1: solo tras --confirm y referencia (CR-026)


if __name__ == "__main__":
    sys.exit(main())
