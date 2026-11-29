"""Snapshot histórica sellada de BTC/USDT (FEAT-015; REQ-G-109, REQ-G-101, REQ-G-102; DEC-013;
DEC-005 P10; DEC-017 Q46; CR-023 §C.1, §C.6, §C.7; TC-ML-015, TC-ML-016, TC-ML-017).

CR-023 (bloque B2, lado de desarrollo): hay dos clases de snapshot, distinguidas por `kind` en el
manifiesto (esquema 2.0.0).

- `development`: región de desarrollo [range_start, D_dev) con `D_dev` exclusivo (medianoche UTC),
  un único `train_val.parquet` (columna `interval`) y corte Train:Validation 5:2 por fecha, en
  aritmética entera, idéntico para 1d, 4h y 1h. No tiene `oos` ni `lockbox`; el constructor
  `build_snapshot` solo construye este tipo. Rechaza el cierre si algún intervalo termina en o
  después del inicio de una ventana reservada activa (comprobación INYECTADA: la fuente
  autoritativa de ventanas pendiente de B5; no es una garantía operativa).
- `evaluation`: `context` + (`oos` | `lockbox`) de una ventana `EXP-NNNN/OOS|LOCKBOX`, sin
  `train_val`. En B2 solo existe su validación de esquema (`validate_manifest`) y el sellado;
  su constructor, la lectura del `context`, la regla OOS-antes-que-LOCKBOX y las comprobaciones
  V pertenecen a bloques posteriores (B6).
- Un manifiesto sin `kind`, con `kind` desconocido o de esquema anterior se rechaza
  (Fail-Closed).

Descarga y confirmación (sin cambios respecto a FEAT-015):
- Fuente: Binance REST público GET /api/v3/klines, 1d/4h/1h, desde 2017-08-17, limit=1000
  iterando con startTime; solo velas cerradas según la hora del servidor de Binance. La
  descarga de cada intervalo debe llegar hasta su última vela cerrada esperada (la anterior a
  `D_dev`): una respuesta truncada aborta la snapshot (QA3-02).
- Rango común [range_start, D_dev): range_start = medianoche del primer día con datos. La
  rejilla de cada intervalo cubre desde su primera vela (inicio de cotización, que debe caer en
  el primer día y se declara en el manifiesto) hasta `D_dev`; una vela faltante dentro es una
  fila con OHLCV NaN, sin interpolar, y se cuenta.
- Digest canónico de contenido (CR-023 §C.6.5): SHA-256 por intervalo de las filas ordenadas por
  (`interval`, `open_time`), con los números en IEEE-754 binary64 big-endian y un único NaN
  canónico; se calcula en memoria antes de escribir y sellar y se guarda con filas y huecos.
- Parquet fuera de Git (var/snapshots/<id>/). Se escribe en un directorio temporal y se
  renombra al final (QA3-15). `train_val` queda de solo lectura (0o444); `context`, `oos` y
  `lockbox` (snapshots de evaluación) quedan sin permisos (0o000). Manifiesto con SHA-256 por
  archivo y versiones de las librerías escritoras en el repositorio.
- Confirmación (QA3R2-02): el manifiesto es el punto de confirmación; una snapshot solo es
  consumible (PartitionLoader, verify_snapshot) si su manifiesto existe. Orden: manifiesto
  temporal → renombrado del directorio de datos → `os.replace` del manifiesto (atómico). Un
  fallo en el proceso en cualquier punto deshace el directorio de datos y el manifiesto
  temporal. Si el proceso muere sin poder deshacer, queda un directorio de datos sin
  manifiesto: no es consumible, y el siguiente intento lo aparta como
  `.incomplete-<id>-<marca>` (sin borrarlo) y lo deja anotado en el manifiesto nuevo.
- Sellado (QA3R2-08; decisión del propietario 2026-11-24, sin CR): el modo 0o000 solo protege
  si el sistema lo aplica. Se exige un usuario distinto de root, un sistema de archivos con
  permisos POSIX y un sellado verificado; si no se puede garantizar, se BLOQUEA (SealingError),
  sin excepciones ni mecanismo de omisión. La sonda previa de `build_snapshot` (archivo
  temporal en 0o000 + `os.access`, siempre borrado) se ejecuta antes de descargar y antes de
  apartar un directorio huérfano. `enforce_sealing` actúa por tipo: sella los archivos
  presentes entre `context`/`oos`/`lockbox` (una snapshot de desarrollo no tiene ninguno) y
  nunca falla por clave ausente. Si un archivo sellado tiene otro modo (p. ej. 0o400 por un
  SIGKILL durante una lectura), se vuelve a sellar a 0o000 y se avisa (SealingWarning); solo se
  bloquea si tras volver a sellarlo sigue siendo legible.
- Identificadores (QA3R2-08): `valid_snapshot_id` usa `fullmatch` (sin salto de línea final).
  `load_manifest` rechaza un manifiesto cuyo `snapshot_id` no sea válido, porque de él se
  deriva la ruta de los datos.
"""
import contextlib
import fcntl
import hashlib
import json
import math
import os
import platform
import re
import shutil
import stat
import struct
import sys
import tempfile
import warnings
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow
import pyarrow.parquet as pq

from swingpilot.market_data import BinancePublicClient, Candle, interval_ms, last_closed_open_time
from swingpilot.market_data.binance_public import KLINES_LIMIT, SyntheticTransport
from swingpilot.market_data.candles import SYMBOL, closed_only, ms_to_iso

from . import c3_policy as C3
from .c3_policy import C3Authorization

START_DATE = "2017-08-17"                 # DEC-013: primer dato de BTC/USDT en Binance
TRAIN_VAL_RATIO = (5, 2)                  # CR-023 §C.1 (P1): Train = primeros 5/7, Validation = últimos 2/7
SEALED = ("oos", "lockbox")               # particiones de evaluación final consumibles (registro de experimentos)
SEALED_FILES = ("context", "oos", "lockbox")   # archivos sellados 0o000 (snapshots de evaluación)
SNAPSHOT_INTERVALS = ("1d", "4h", "1h")
KIND_DEVELOPMENT, KIND_EVALUATION = "development", "evaluation"
MANIFEST_SCHEMA_VERSION = "2.1.0"           # 2.1.0 (CR-026): contadores de huecos/exclusiones y `exclusion_policy`; 2.0.0 se rechaza
COLUMNS = ["interval", "open_time", "close_time", "open", "high", "low", "close", "volume"]
DAY_MS = 86_400_000
SNAPSHOT_ID = re.compile(r"^SNAP-[0-9]{4}$|^SNAP-TEST[A-Z0-9-]*$")   # usar con fullmatch (QA3R2-08)
WINDOW_ID = re.compile(r"EXP-[0-9]{4}/(OOS|LOCKBOX)")                 # usar con fullmatch (CR-023 §C.1)
D_DEV_FORMAT = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
SHA256_HEX = re.compile(r"[0-9a-f]{64}")
MODE_READONLY = stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH
MODE_SEALED = 0
CANONICAL_NAN = b"\x7f\xf8\x00\x00\x00\x00\x00\x00"       # 0x7FF8000000000000
CANONICAL_DIGEST_ALGORITHM = (
    "canonical-content-v1: sha256 por intervalo de las filas ordenadas por (interval, open_time); por fila: "
    "longitud del intervalo (1 byte) + intervalo ASCII + open_time, close_time, open, high, low, close, volume "
    "como IEEE-754 binary64 big-endian ('>d'); marcas de tiempo enteras con |x| < 2**53; cualquier NaN como "
    "0x7FF8000000000000; sin otra normalización")
_DIGEST_FIELDS = ("open_time", "close_time", "open", "high", "low", "close", "volume")


class SnapshotError(RuntimeError):
    pass


class SealingWarning(UserWarning):
    """Un archivo sellado tenía otro modo y se volvió a sellar (QA3R2-08)."""


class SealingError(SnapshotError):
    """No se puede garantizar el sellado efectivo de los archivos sellados: se bloquea (QA3R2-08)."""


@dataclass(frozen=True)
class ReservedWindow:
    """Ventana de evaluación ACTIVA (reservada, ni consumida ni liberada), en ms UTC [start, end).

    Interfaz INYECTADA (CR-023 §C.6.5, «Separación verificable»): quien llama es responsable de
    entregar solo ventanas activas. La fuente autoritativa de ventanas reservadas está pendiente
    (B5); esta comprobación no es una garantía operativa por sí sola."""
    window_id: str
    start_ms: int
    end_ms: int

    def __post_init__(self):
        if not (isinstance(self.window_id, str) and WINDOW_ID.fullmatch(self.window_id)):
            raise SnapshotError(f"ventana reservada con window_id no válido: {self.window_id!r}")
        for name in ("start_ms", "end_ms"):
            v = getattr(self, name)
            if isinstance(v, bool) or not isinstance(v, int):
                raise SnapshotError(f"ventana reservada {self.window_id}: {name} debe ser entero (ms)")
        if not self.start_ms < self.end_ms:
            raise SnapshotError(f"ventana reservada {self.window_id}: inicio no anterior al fin")


_SEALING_REQUIREMENT = ("se exige un usuario distinto de root y un sistema de archivos con permisos "
                        "POSIX en el que el modo 0o000 impida la lectura")


def check_sealing_supported(directory: Path) -> None:
    """Sonda previa (QA3R2-08): SealingError si el proceso es root o si un archivo en 0o000
    dentro de `directory` sigue siendo legible. El archivo de sonda se borra siempre."""
    if os.geteuid() == 0:
        raise SealingError(f"el proceso se ejecuta como root: el sellado no es efectivo; {_SEALING_REQUIREMENT}")
    fd, probe = tempfile.mkstemp(prefix=".seal-probe-", dir=directory)
    try:
        os.close(fd)
        os.chmod(probe, MODE_SEALED)
        readable = os.access(probe, os.R_OK)
    finally:
        try:
            os.chmod(probe, stat.S_IRUSR | stat.S_IWUSR)
        finally:
            os.unlink(probe)
    if readable:
        raise SealingError(f"un archivo en 0o000 sigue siendo legible en {directory}; {_SEALING_REQUIREMENT}")


def valid_snapshot_id(snapshot_id) -> bool:
    return isinstance(snapshot_id, str) and SNAPSHOT_ID.fullmatch(snapshot_id) is not None


_DIR_FLAGS = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
_PATH_FLAGS = getattr(os, "O_PATH", 0) | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)


def _proc_path(fd: int) -> str:
    return f"/proc/self/fd/{fd}"


def _require_fd_mechanism(error_cls) -> None:
    """D4-SEC-FIX-R1: fchmod no funciona sobre O_PATH; el cambio de modo ligado al objeto validado usa
    chmod sobre /proc/self/fd/N (sigue el enlace mágico al inodo, nunca al nombre). Sin ese mecanismo: Fail-Closed."""
    if not getattr(os, "O_PATH", 0) or not os.path.isdir("/proc/self/fd"):
        raise error_cls("mecanismo de permisos ligado a descriptor no disponible (O_PATH y /proc requeridos)")


def _safe_file_name(file_name: str, error_cls=SnapshotError) -> str:
    if not isinstance(file_name, str) or not file_name or file_name in (".", "..") or "/" in file_name or "\\" in file_name:
        raise error_cls(f"nombre de archivo no autorizado: {file_name!r}")
    return file_name


def _open_directory_chain(directory, error_cls=SnapshotError) -> int:
    """Abre `directory` componente a componente desde la raíz de confianza `/` con openat(O_NOFOLLOW|O_DIRECTORY):
    ningún componente (intermedio ni final) puede ser un enlace simbólico y cada paso es relativo al descriptor
    anterior, así sustituir un directorio ya recorrido no redirige el acceso. Devuelve el descriptor del directorio."""
    absolute = Path(os.path.abspath(os.fspath(directory)))
    if ".." in Path(os.fspath(directory)).parts:
        raise error_cls(f"ruta con '..' no autorizada: {directory}")
    cur = os.open("/", _DIR_FLAGS)
    try:
        for comp in absolute.parts[1:]:
            try:
                nxt = os.open(comp, _DIR_FLAGS, dir_fd=cur)
            except FileNotFoundError as exc:
                raise error_cls(f"ruta inexistente: {directory}") from exc
            except OSError as exc:            # ELOOP (enlace simbólico) o ENOTDIR
                raise error_cls(f"componente de ruta no autorizado (simbólico o no directorio): {comp}") from exc
            os.close(cur)
            cur = nxt
        return cur
    except BaseException:
        os.close(cur)
        raise


def _open_object(dir_fd: int, name: str, what: str, error_cls) -> tuple[int, os.stat_result]:
    """Abre el objeto `name` (sin seguir enlaces, sin requerir permisos de lectura) como descriptor O_PATH y valida
    el objeto realmente abierto: archivo regular y exactamente un enlace. Devuelve (fd, fstat)."""
    _require_fd_mechanism(error_cls)
    try:
        pfd = os.open(name, _PATH_FLAGS, dir_fd=dir_fd)
    except OSError as exc:
        raise error_cls(f"{what}: no se pudo abrir de forma segura ({exc.strerror})") from exc
    try:
        st = os.fstat(pfd)
        if stat.S_ISLNK(st.st_mode):
            raise error_cls(f"{what}: archivo simbólico no autorizado")
        if not stat.S_ISREG(st.st_mode):
            raise error_cls(f"{what}: archivo no regular no autorizado")
        if st.st_nlink != 1:
            raise error_cls(f"{what}: hardlinks no autorizados")
        return pfd, st
    except BaseException:
        os.close(pfd)
        raise


def _read_all(path_or_fd_path: str, expected: os.stat_result, what: str, error_cls) -> bytes:
    """Reabre el MISMO inodo validado (vía /proc/self/fd/N, no por nombre) y lo lee entero."""
    fd = os.open(path_or_fd_path, os.O_RDONLY | getattr(os, "O_CLOEXEC", 0))
    try:
        opened = os.fstat(fd)
        if (opened.st_dev, opened.st_ino) != (expected.st_dev, expected.st_ino) or opened.st_nlink != 1:
            raise error_cls(f"{what}: objeto reemplazado o con enlaces no autorizados")
        chunks = []
        while True:
            chunk = os.read(fd, 1 << 20)
            if not chunk:
                break
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def open_regular_file(path: Path, error_cls=SnapshotError) -> bytes:
    """Lee un archivo regular sin seguir enlaces (ni en componentes intermedios); exige nlink=1 sobre el objeto abierto."""
    path = Path(path)
    name = _safe_file_name(path.name, error_cls)
    dir_fd = pfd = None
    try:
        dir_fd = _open_directory_chain(path.parent, error_cls)
        pfd, st = _open_object(dir_fd, name, str(path), error_cls)
        return _read_all(_proc_path(pfd), st, str(path), error_cls)
    except error_cls:
        raise
    except OSError as exc:
        raise error_cls(f"no se pudo abrir el archivo regular seguro: {path}") from exc
    finally:
        for fd in (pfd, dir_fd):
            if fd is not None:
                os.close(fd)


def open_sealed_regular_file(path: Path, error_cls=SnapshotError) -> bytes:
    """Lee brevemente un archivo sellado (0o000): el objeto se valida una vez (O_PATH) y tanto el desbloqueo, la
    lectura como el re-sellado actúan sobre ese mismo inodo mediante el descriptor; ningún chmod usa el nombre."""
    path = Path(path)
    name = _safe_file_name(path.name, error_cls)
    dir_fd = pfd = None
    unsealed = False
    try:
        dir_fd = _open_directory_chain(path.parent, error_cls)
        pfd, st = _open_object(dir_fd, name, str(path), error_cls)
        proc = _proc_path(pfd)
        os.chmod(proc, stat.S_IRUSR)
        unsealed = True
        return _read_all(proc, st, str(path), error_cls)
    except error_cls:
        raise
    except OSError as exc:
        raise error_cls(f"no se pudo abrir el archivo sellado seguro: {path}") from exc
    finally:
        if unsealed:
            try:
                os.chmod(_proc_path(pfd), MODE_SEALED)
            except OSError:
                pass
        for fd in (pfd, dir_fd):
            if fd is not None:
                os.close(fd)


@contextlib.contextmanager
def sealing_lock(data_dir: Path):
    """FIX-C (QA-C1-04): exclusión mutua (flock exclusivo sobre el directorio de datos, sin crear archivos)
    entre la lectura autorizada de un archivo sellado (chmod 0o400 + open) y `enforce_sealing` (re-sellado).
    Sección crítica corta y hoja: no se toma ningún otro bloqueo dentro, así no hay interbloqueos. Si no
    puede adquirirse, la excepción se propaga (Fail-Closed). El descriptor se cierra siempre."""
    fd = os.open(data_dir, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)                    # cerrar libera el flock


def enforce_sealing(data_dir: Path, files: dict) -> list[str]:
    """Vuelve a sellar los archivos sellados presentes en `files` (`context`, `oos`, `lockbox`; una
    snapshot de desarrollo no tiene ninguno) si su modo no es 0o000 (aviso SealingWarning) y
    lanza SealingError si el proceso es root o si, tras ello, puede leerlos. Devuelve los avisos
    de re-sellado. No lee su contenido."""
    if os.geteuid() == 0:
        raise SealingError(f"el proceso se ejecuta como root: el sellado no es efectivo; {_SEALING_REQUIREMENT}")
    data_dir = Path(data_dir)
    notes, readable = [], []
    dir_fd = None
    try:
        dir_fd = _open_directory_chain(data_dir, SealingError)
    except OSError as exc:
        raise SealingError(f"no se pudo verificar el sellado seguro: {exc}") from exc
    try:
        fcntl.flock(dir_fd, fcntl.LOCK_EX)           # mismo directorio validado; se libera al cerrar
        if True:
            for part in SEALED_FILES:
                if part not in files:
                    continue
                name = _safe_file_name(files[part]["file"], SealingError)
                try:
                    os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
                except FileNotFoundError:
                    continue
                pfd, st = _open_object(dir_fd, name, part, SealingError)   # valida el objeto abierto
                try:
                    proc = _proc_path(pfd)
                    mode = stat.S_IMODE(st.st_mode)
                    if mode != MODE_SEALED:
                        os.chmod(proc, MODE_SEALED)        # sobre el inodo validado, no sobre el nombre
                        notes.append(f"{part}: modo {oct(mode)} en lugar de 0o000; se volvió a sellar "
                                     "(posible lectura interrumpida)")
                    if os.access(proc, os.R_OK):
                        readable.append(part)
                finally:
                    os.close(pfd)
    except OSError as exc:
        raise SealingError(f"no se pudo verificar el sellado seguro: {exc}") from exc
    finally:
        os.close(dir_fd)
    for note in notes:
        warnings.warn(note, SealingWarning, stacklevel=2)
    if readable:
        raise SealingError(f"el sellado 0o000 no es efectivo para {', '.join(readable)}: el proceso puede "
                           f"leer el archivo; {_SEALING_REQUIREMENT}")
    return notes


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _date_ms(s: str) -> int:
    return int(datetime.strptime(s, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000)


def parse_d_dev(d_dev) -> int:
    """`D_dev` ("YYYY-MM-DD", medianoche UTC) → ms. Cualquier otro formato es un error."""
    if not isinstance(d_dev, str) or not D_DEV_FORMAT.fullmatch(d_dev):
        raise SnapshotError(f"d_dev no válido: {d_dev!r} (formato YYYY-MM-DD)")
    try:
        return _date_ms(d_dev)
    except ValueError as exc:
        raise SnapshotError(f"d_dev no válido: {d_dev!r}") from exc


def compute_train_end(range_start: int, d_dev_ms: int) -> int:
    """Fin exclusivo de Train (CR-023 §C.1, P1): primeros 5/7 del rango por fecha, en aritmética
    entera y hacia abajo hasta la medianoche UTC; idéntico para 1d, 4h y 1h."""
    span = d_dev_ms - range_start
    if span <= 0:
        raise SnapshotError("rango vacío: d_dev no es posterior al inicio del rango")
    train_end = (range_start + span * TRAIN_VAL_RATIO[0] // sum(TRAIN_VAL_RATIO)) // DAY_MS * DAY_MS
    if not range_start < train_end < d_dev_ms:
        raise SnapshotError(f"corte Train/Validation fuera de rango: {ms_to_iso(train_end)}")
    return train_end


def to_grid_frame(interval: str, candles: list[Candle], first_open: int, end_exclusive: int) -> pd.DataFrame:
    """Rejilla completa de open_time en [first_open, end_exclusive); faltantes como NaN."""
    iv = interval_ms(interval)
    by_t = {c.open_time: c for c in candles}
    rows = []
    for t in range(first_open, end_exclusive, iv):
        c = by_t.get(t)
        if c is None:
            rows.append((interval, t, t + iv - 1) + (float("nan"),) * 5)
        else:
            rows.append((interval, t, c.close_time, c.open, c.high, c.low, c.close, c.volume))
    df = pd.DataFrame(rows, columns=COLUMNS)
    return df.astype({"open_time": "int64", "close_time": "int64"})


def _pack_timestamp(x, what: str) -> bytes:
    if isinstance(x, bool) or not isinstance(x, (int, np.integer)):
        raise SnapshotError(f"digest canónico: {what} debe ser un entero, no {x!r}")
    x = int(x)
    if abs(x) >= 2 ** 53:
        raise SnapshotError(f"digest canónico: {what}={x} fuera de |x| < 2**53")
    return struct.pack(">d", float(x))


_OHLCV = ["open", "high", "low", "close", "volume"]


def check_row_integrity(df: pd.DataFrame, where: str = "snapshot") -> None:
    """D4-FINITE-FIX: cada fila es una vela con OHLCV finito o un hueco explícito (los cinco campos NaN).

    Rechaza filas con NaN parcial y cualquier ±infinito. No altera el digest ni modifica datos."""
    missing = [c for c in _OHLCV if c not in df.columns]
    if missing:
        raise SnapshotError(f"{where}: faltan columnas {missing}")
    try:
        vals = df[_OHLCV].to_numpy(dtype="float64")
    except (TypeError, ValueError) as exc:
        raise SnapshotError(f"{where}: OHLCV no numérico") from exc
    nan = np.isnan(vals)
    if np.isinf(vals).any():
        raise SnapshotError(f"{where}: OHLCV con valor infinito")
    if (nan.any(axis=1) & ~nan.all(axis=1)).any():
        raise SnapshotError(f"{where}: fila con NaN parcial (solo se admite el hueco con los cinco campos NaN)")


def _pack_number(x, what: str) -> bytes:
    try:
        f = float(x)
    except (TypeError, ValueError) as exc:
        raise SnapshotError(f"digest canónico: {what} no numérico: {x!r}") from exc
    if math.isinf(f):
        raise SnapshotError(f"digest canónico: {what} infinito")
    return CANONICAL_NAN if math.isnan(f) else struct.pack(">d", f)


def canonical_content_digest(df: pd.DataFrame, excluded: dict[str, int] | None = None) -> dict[str, dict]:
    """Digest canónico de contenido (CR-023 §C.6.5), función pura y determinista.

    Por intervalo: {"sha256", "rows", "gaps", "original_gaps", "excluded_early_close", "nan_slots"} (CR-026
    §B.9.2; `gaps` = `nan_slots` = filas con `close` NaN = originales + excluidas). `excluded` da, por intervalo, las
    ranuras NaN excluidas por la política (por defecto 0: ninguna). Las filas se
    ordenan por (`interval`, `open_time`) —el orden de entrada no influye—; por fila se serializa
    el intervalo (1 byte de longitud + ASCII) y open_time, close_time, open, high, low, close,
    volume como IEEE-754 binary64 big-endian. Las marcas de tiempo deben ser enteros con
    |x| < 2**53; cualquier NaN se escribe como 0x7FF8000000000000; no hay otra normalización.
    Un (interval, open_time) duplicado o una columna ausente es un error."""
    missing = [c for c in COLUMNS if c not in df.columns]
    if missing:
        raise SnapshotError(f"digest canónico: faltan columnas {missing}")
    check_row_integrity(df, "digest canónico")
    rows = []
    for tup in df[COLUMNS].itertuples(index=False, name=None):
        iv = tup[0]
        if not isinstance(iv, str) or not iv.isascii() or not 0 < len(iv) < 256:
            raise SnapshotError(f"digest canónico: intervalo no válido {iv!r}")
        rows.append(tup)
    rows.sort(key=lambda r: (r[0], int(r[1])))
    hashers: dict[str, "hashlib._Hash"] = {}
    counts: dict[str, list[int]] = {}
    prev = None
    for tup in rows:
        iv = tup[0]
        key = (iv, int(tup[1]))
        if key == prev:
            raise SnapshotError(f"digest canónico: fila duplicada {key}")
        prev = key
        h = hashers.setdefault(iv, hashlib.sha256())
        c = counts.setdefault(iv, [0, 0])
        buf = bytes([len(iv)]) + iv.encode("ascii")
        buf += _pack_timestamp(tup[1], "open_time") + _pack_timestamp(tup[2], "close_time")
        for name, value in zip(_DIGEST_FIELDS[2:], tup[3:]):
            buf += _pack_number(value, name)
        h.update(buf)
        c[0] += 1
        c[1] += int(bool(pd.isna(tup[6])))                     # hueco: `close` NaN
    excluded = excluded or {}
    out = {}
    for iv in sorted(hashers):
        ex = excluded.get(iv, 0)
        if not (_is_int(ex) and 0 <= ex <= counts[iv][1]):
            raise SnapshotError(f"digest canónico: exclusiones de {iv} ({ex!r}) exceden las ranuras NaN")
        out[iv] = {"sha256": hashers[iv].hexdigest(), "rows": counts[iv][0], "gaps": counts[iv][1],
                   "original_gaps": counts[iv][1] - ex, "excluded_early_close": ex, "nan_slots": counts[iv][1]}
    return out


@dataclass
class SnapshotResult:
    manifest: dict
    manifest_path: Path
    data_dir: Path
    sealing_warnings: list[str] = field(default_factory=list)


def check_reserved_windows(last_open_by_interval: dict[str, int], reserved_windows: Sequence[ReservedWindow]) -> None:
    """Una snapshot de desarrollo no puede contener datos de una ventana reservada activa: su
    último `open_time` (de cada intervalo) debe ser anterior al inicio de toda ventana activa
    (CR-023 §C.6.5). Comprobación inyectada; la fuente autoritativa de ventanas está pendiente (B5)."""
    for w in reserved_windows:
        for iv, last in last_open_by_interval.items():
            if last >= w.start_ms:
                raise SnapshotError(
                    f"la snapshot de desarrollo ({iv}, último open_time {ms_to_iso(last)}) alcanza la ventana "
                    f"reservada {w.window_id} (inicio {ms_to_iso(w.start_ms)})")


def build_snapshot(client: BinancePublicClient, snapshot_id: str, data_root: Path, manifest_dir: Path, *,
                   d_dev: str, reserved_windows: Sequence[ReservedWindow], start_date: str = START_DATE,
                   reserved_windows_source=None, injected_only: bool = False,
                   c3_authorization: C3Authorization | None = None,
                   now=lambda: datetime.now(timezone.utc)) -> SnapshotResult:
    """Construye la snapshot de DESARROLLO [range_start, d_dev) (CR-023 §C.1). `reserved_windows`
    son las ventanas ACTIVAS entregadas por quien llama; `reserved_windows_source` (B5,
    `evaluation_snapshot.reserved_windows_source`) añade las derivadas del registro y del almacén. No construye snapshots de evaluación."""
    if not valid_snapshot_id(snapshot_id):
        raise SnapshotError(f"identificador de snapshot no válido: {snapshot_id!r}")
    if c3_authorization is not None and type(c3_authorization) is not C3Authorization:     # E1 (CR-026)
        raise SnapshotError("c3_authorization no válida: la exclusión controlada exige una autorización D4 de desarrollo")
    d_dev_ms = parse_d_dev(d_dev)
    windows = list(reserved_windows)
    if injected_only and type(getattr(client, "_transport", None)) is not SyntheticTransport:
        # FIX-B/D-2: no es un modo de producción. Solo se admite con un `SyntheticTransport` declarado
        # explícitamente (tipo exacto); un transporte arbitrario inyectado o el de red no lo habilitan, e
        # importar pytest tampoco.
        raise SnapshotError("injected_only solo es válido en pruebas: en producción se exige la fuente autoritativa")
    if reserved_windows_source is None and not injected_only:   # B5-01: sin fuente autoritativa no hay exclusión verificable
        raise SnapshotError("falta reserved_windows_source (fuente autoritativa de ventanas reservadas, C.6.5); "
                            "solo las pruebas pueden usar injected_only=True")
    if reserved_windows_source is not None:   # B5: fuente autoritativa (registro + almacén), Fail-Closed
        try:
            windows += list(reserved_windows_source())
        except SnapshotError:
            raise
        except Exception as exc:
            raise SnapshotError(f"fuente de ventanas reservadas no verificable: {exc!r}") from exc
    if not all(isinstance(w, ReservedWindow) for w in windows):
        raise SnapshotError("reserved_windows debe contener solo ReservedWindow")
    data_root, manifest_dir = Path(data_root), Path(manifest_dir)
    data_dir = data_root / snapshot_id
    manifest_path = manifest_dir / f"{snapshot_id}.json"
    if manifest_path.exists():
        raise SnapshotError(f"la snapshot {snapshot_id} ya existe: una snapshot no se reescribe")
    # QA3R2-08: sonda de sellado antes de descargar y antes de apartar un huérfano
    created_root = not data_root.exists()
    data_root.mkdir(parents=True, exist_ok=True)
    try:
        check_sealing_supported(data_root)
        prepared = _download_and_prepare(client, start_date, d_dev_ms, windows, now, c3_authorization)
    except BaseException:
        if created_root:
            try:
                data_root.rmdir()
            except OSError:
                pass
        raise
    (downloaded_at, server_ms, range_start, first_open, frames, train_end, digests, exclusions) = prepared

    data_root.mkdir(parents=True, exist_ok=True)
    manifest_dir.mkdir(parents=True, exist_ok=True)
    quarantined = None
    if data_dir.exists():                 # sin manifiesto: construcción interrumpida (QA3R2-02)
        quarantined = f".incomplete-{snapshot_id}-{now().strftime('%Y%m%dT%H%M%SZ')}-{os.getpid()}"
        os.rename(data_dir, data_root / quarantined)
    tmp_dir = Path(tempfile.mkdtemp(prefix=f".tmp-{snapshot_id}-", dir=data_root))
    tmp_manifest = manifest_path.with_suffix(".json.tmp")
    renamed = False
    try:
        out = pd.concat([frames[iv] for iv in SNAPSHOT_INTERVALS], ignore_index=True)
        stats = {}
        for iv in SNAPSHOT_INTERVALS:
            sel = frames[iv]
            nan_slots = int(sel["close"].isna().sum())
            n_ex = sum(1 for r in exclusions if r["interval"] == iv)
            stats[iv] = {"rows": int(len(sel)), "gaps": nan_slots, "original_gaps": nan_slots - n_ex,
                         "excluded_early_close": n_ex, "nan_slots": nan_slots,
                         "first_open_time_utc": ms_to_iso(int(sel["open_time"].min())),
                         "last_open_time_utc": ms_to_iso(int(sel["open_time"].max()))}
        path = tmp_dir / "train_val.parquet"
        pq.write_table(pyarrow.Table.from_pandas(out, preserve_index=False), path)
        files = {"train_val": {"file": "train_val.parquet", "sha256": sha256_file(path), "rows": int(len(out)),
                               "per_interval": stats, "canonical_digest": digests}}
        os.chmod(path, MODE_READONLY)
        sealing_notes = enforce_sealing(tmp_dir, files)       # QA3R2-08: antes de confirmar
        manifest = _manifest(client, snapshot_id, downloaded_at, server_ms, start_date, range_start, d_dev, d_dev_ms,
                             first_open, train_end, files, quarantined, windows,
                             max(int(frames[iv]["open_time"].max()) for iv in SNAPSHOT_INTERVALS), exclusions,
                             c3_authorization is not None)
        validate_manifest(manifest)                           # CR-026: consistencia interna antes de confirmar (revierte si falla)
        with open(tmp_manifest, "w") as fh:
            fh.write(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.rename(tmp_dir, data_dir)
        renamed = True
        os.replace(tmp_manifest, manifest_path)          # confirmación (QA3R2-02)
    except BaseException:
        _remove_tree(data_dir if renamed else tmp_dir)
        tmp_manifest.unlink(missing_ok=True)
        raise
    return SnapshotResult(manifest, manifest_path, data_dir, sealing_notes)


def _load_allowlist() -> list[dict]:
    try:
        return C3.load_allowlist()
    except C3.C3PolicyError as exc:
        raise SnapshotError(f"exclusión controlada: lista permitida no válida: {exc}") from exc


def _download_and_prepare(client, start_date, d_dev_ms, windows, now, c3=None):
    """Descarga, rejillas, corte 5:2, digests y comprobación de ventanas reservadas; no escribe nada."""
    downloaded_at = now().strftime("%Y-%m-%dT%H:%M:%SZ")
    server_ms = client.server_time_ms()
    if d_dev_ms > server_ms:
        raise SnapshotError(f"los datos no llegan a d_dev ({ms_to_iso(d_dev_ms)}): hora del servidor "
                            f"{ms_to_iso(server_ms)}")
    start_ms = _date_ms(start_date)
    if d_dev_ms <= start_ms:
        raise SnapshotError(f"d_dev ({ms_to_iso(d_dev_ms)}) no es posterior al inicio del rango")
    candles: dict[str, list[Candle]] = {}
    allowlist = _load_allowlist() if c3 is not None else None      # E8: verificada antes de usar registros
    allow_by_key = {(r["interval"], r["open_time"]): r for r in allowlist or []}
    exclusions: list[dict] = []
    for iv in SNAPSHOT_INTERVALS:
        end = last_closed_open_time(iv, d_dev_ms)             # última vela cerrada antes de D_dev
        try:
            if c3 is None:
                cs = closed_only(client.klines_range(iv, start_ms, end, require_end=True), server_ms)
            else:                                             # ruta D4 de desarrollo con exclusión controlada (E1–E8)
                cs, ex = C3.partition_rows(iv, client.klines_range_raw(iv, start_ms, end), server_ms=server_ms,
                                           end_open=end, allow_by_key=allow_by_key)
                exclusions += ex
        except Exception as exc:
            raise SnapshotError(f"descarga de {iv} fallida o incompleta: {exc}") from exc
        if not cs:
            raise SnapshotError(f"sin datos para {iv}")
        candles[iv] = cs
    range_start = min(cs[0].open_time for cs in candles.values()) // DAY_MS * DAY_MS
    if not range_start < d_dev_ms:
        raise SnapshotError("d_dev no es posterior al inicio del rango")
    first_open, frames = {}, {}
    for iv in SNAPSHOT_INTERVALS:
        first = candles[iv][0].open_time
        if first >= range_start + DAY_MS:
            raise SnapshotError(f"{iv}: la primera vela ({ms_to_iso(first)}) no cae en el primer día del rango")
        if candles[iv][-1].open_time < d_dev_ms - interval_ms(iv):
            raise SnapshotError(f"{iv}: los datos no llegan a d_dev ({ms_to_iso(d_dev_ms)})")
        first_open[iv] = first
        frames[iv] = to_grid_frame(iv, [c for c in candles[iv] if c.open_time < d_dev_ms], first, d_dev_ms)
    train_end = compute_train_end(range_start, d_dev_ms)
    check_reserved_windows({iv: int(frames[iv]["open_time"].max()) for iv in SNAPSHOT_INTERVALS}, windows)
    if c3 is not None:                                        # conjunto completo antes de publicar nada como válido
        try:
            exclusions = C3.verify_exact_set(exclusions, allowlist)
        except C3.C3PolicyError as exc:
            raise SnapshotError(f"exclusión controlada: {exc}") from exc
    digests = canonical_content_digest(pd.concat([frames[iv] for iv in SNAPSHOT_INTERVALS], ignore_index=True),
                                       {iv: sum(1 for r in exclusions if r["interval"] == iv) for iv in SNAPSHOT_INTERVALS})
    return downloaded_at, server_ms, range_start, first_open, frames, train_end, digests, exclusions


def _remove_tree(directory: Path) -> None:
    for p in directory.glob("*"):
        if p.is_symlink():
            p.unlink(missing_ok=True)
        else:
            os.chmod(p, stat.S_IWUSR | stat.S_IRUSR)
    shutil.rmtree(directory, ignore_errors=True)


def _manifest(client, snapshot_id, downloaded_at, server_ms, start_date, range_start, d_dev, d_dev_ms,
              first_open, train_end, files, quarantined, windows, last_open_ms, exclusions=(), c3_enabled=False) -> dict:
    per = files["train_val"]["per_interval"]
    return {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "kind": KIND_DEVELOPMENT,
        "snapshot_id": snapshot_id,
        "window_id": None,
        "d_dev": d_dev,
        "d_dev_ms": d_dev_ms,
        "downloaded_at_utc": downloaded_at,
        "binance_server_time_utc": ms_to_iso(server_ms),
        "source": {"base_url": client.base_url, "endpoint": "GET /api/v3/klines", "symbol": SYMBOL,
                   "intervals": list(SNAPSHOT_INTERVALS), "limit": KLINES_LIMIT, "start_date": start_date,
                   "only_closed_candles": True, "require_complete_download": True},
        "range": {"start_ms": range_start, "start_utc": ms_to_iso(range_start),
                  "end_exclusive_utc": ms_to_iso(d_dev_ms),
                  "last_open_time_ms": last_open_ms},
        "listing_start": {iv: {"first_open_time_utc": ms_to_iso(first_open[iv]),
                               "rows_before_first_candle_excluded": (first_open[iv] - range_start) // interval_ms(iv)}
                          for iv in SNAPSHOT_INTERVALS},
        "split": {"train_validation": f"{TRAIN_VAL_RATIO[0]}:{TRAIN_VAL_RATIO[1]}",
                  "method": "cronológico por fecha, aritmética entera; corte idéntico para 1d, 4h y 1h"},
        "cuts_utc": {"train_end_exclusive": ms_to_iso(train_end)},
        "cuts_ms": {"train_end": train_end},
        "gaps_total": {iv: per[iv]["nan_slots"] for iv in SNAPSHOT_INTERVALS},
        "exclusion_policy": ({"policy_id": C3.POLICY_C3, "allowlist_sha256": C3.ALLOWLIST_SHA256,
                              "exclusions_digest": C3.exclusions_digest(list(exclusions)), "exclusions": list(exclusions)}
                             if c3_enabled else
                             {"policy_id": C3.POLICY_NONE, "allowlist_sha256": None,
                              "exclusions_digest": C3.EMPTY_EXCLUSIONS_DIGEST, "exclusions": []}),
        "files": files,
        "canonical_digest_algorithm": CANONICAL_DIGEST_ALGORITHM,
        "file_modes": {"train_val": "0o444"},
        "reserved_windows_checked": [w.window_id for w in windows],
        "writer": {"python": platform.python_version(), "pandas": pd.__version__, "pyarrow": pyarrow.__version__},
        "incomplete_build_quarantined": quarantined,
    }


def _is_int(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def _fail(msg: str):
    raise SnapshotError(f"manifiesto no válido: {msg}")


_COUNTERS = ("gaps", "original_gaps", "excluded_early_close", "nan_slots")


def _check_counters(where: str, iv: str, e) -> None:
    """Contadores 2.1.0 (§B.9.2): enteros ≥ 0, nan_slots = original_gaps + excluded_early_close, gaps == nan_slots ≤ rows."""
    if not (isinstance(e, dict) and all(_is_int(e.get(k)) and e[k] >= 0 for k in _COUNTERS)
            and _is_int(e.get("rows")) and e["rows"] > 0):
        _fail(f"{where}: contadores mal formados para {iv}")
    if e["nan_slots"] != e["original_gaps"] + e["excluded_early_close"] or e["gaps"] != e["nan_slots"] or e["gaps"] > e["rows"]:
        _fail(f"{where}: contadores incoherentes para {iv} (nan_slots = original_gaps + excluded_early_close; gaps == nan_slots ≤ rows)")


def _check_digest(where: str, d) -> None:
    if not isinstance(d, dict) or set(d) != set(SNAPSHOT_INTERVALS):
        _fail(f"{where}: canonical_digest debe cubrir exactamente {list(SNAPSHOT_INTERVALS)}")
    for iv, e in d.items():
        if not (isinstance(e, dict) and set(e) == {"sha256", "rows", *_COUNTERS} and isinstance(e["sha256"], str)
                and SHA256_HEX.fullmatch(e["sha256"])):
            _fail(f"{where}: digest canónico mal formado para {iv}")
        _check_counters(f"{where}.canonical_digest", iv, e)


def _check_file(name: str, info) -> None:
    if not isinstance(info, dict):
        _fail(f"files.{name} mal formado")
    if info.get("file") != f"{name}.parquet":
        _fail(f"files.{name}.file debe ser {name}.parquet")
    if not (isinstance(info.get("sha256"), str) and SHA256_HEX.fullmatch(info["sha256"])):
        _fail(f"files.{name}.sha256 no válido")
    if not (_is_int(info.get("rows")) and info["rows"] > 0):
        _fail(f"files.{name}.rows no válido")
    _check_digest(f"files.{name}", info.get("canonical_digest"))
    per = info.get("per_interval")
    if not (isinstance(per, dict) and set(per) == set(SNAPSHOT_INTERVALS)):
        _fail(f"files.{name}.per_interval debe cubrir exactamente {list(SNAPSHOT_INTERVALS)}")
    for iv, e in per.items():
        _check_counters(f"files.{name}.per_interval", iv, e)
        if any(e[k] != info["canonical_digest"][iv][k] for k in ("rows", *_COUNTERS)):
            _fail(f"files.{name}: per_interval y canonical_digest discrepan para {iv}")


def _check_policy(m: dict, kind: str) -> None:
    """`exclusion_policy` (obligatorio, §B.9.3) y su coherencia con los contadores por intervalo."""
    files = m["files"]
    excluded = {iv: files[name]["per_interval"][iv]["excluded_early_close"]
                for name in files for iv in SNAPSHOT_INTERVALS}
    for name in files:
        for iv in SNAPSHOT_INTERVALS:
            if files[name]["per_interval"][iv]["excluded_early_close"] != files[name]["canonical_digest"][iv]["excluded_early_close"]:
                _fail(f"files.{name}: excluded_early_close discrepa para {iv}")
    if kind == KIND_EVALUATION and any(excluded.values()):
        _fail("una snapshot de evaluación no admite exclusiones")
    if kind == KIND_EVALUATION and (not isinstance(m.get("exclusion_policy"), dict)
                                    or m["exclusion_policy"].get("policy_id") != C3.POLICY_NONE):
        _fail("una snapshot de evaluación declara la política NONE")
    try:
        C3.validate_policy_object(m.get("exclusion_policy"), kind, excluded)
    except C3.C3PolicyError as exc:
        _fail(f"exclusion_policy: {exc}")
    gt = m.get("gaps_total")
    if kind == KIND_DEVELOPMENT and gt != {iv: files["train_val"]["per_interval"][iv]["nan_slots"] for iv in SNAPSHOT_INTERVALS}:
        _fail("gaps_total debe ser nan_slots por intervalo")


def validate_manifest(m) -> dict:
    """Valida el esquema 2.1.0 EXACTO por `kind` (sin migración ni compatibilidad con 2.0.0; CR-026 §B.9.4) (CR-023 §C.1, §C.6.2). Un manifiesto sin `kind`, con
    `kind` desconocido, heredado o mal formado se rechaza (Fail-Closed). Solo valida estructura:
    no lee archivos. Para `evaluation` no hay constructor todavía (B6)."""
    if not isinstance(m, dict):
        _fail("no es un objeto")
    if not valid_snapshot_id(m.get("snapshot_id")):
        raise SnapshotError(f"manifiesto con snapshot_id no válido: {m.get('snapshot_id')!r}")
    kind = m.get("kind")
    if kind not in (KIND_DEVELOPMENT, KIND_EVALUATION):
        _fail(f"kind ausente o desconocido ({kind!r}); los manifiestos heredados sin kind se rechazan")
    if m.get("schema_version") != MANIFEST_SCHEMA_VERSION:
        _fail(f"schema_version {m.get('schema_version')!r} ≠ {MANIFEST_SCHEMA_VERSION}")
    files = m.get("files")
    if not isinstance(files, dict):
        _fail("files ausente")
    d_dev = m.get("d_dev")
    try:
        d_dev_ms = parse_d_dev(d_dev)
    except SnapshotError:
        _fail(f"d_dev no válido: {d_dev!r}")
    if m.get("d_dev_ms") != d_dev_ms:
        _fail("d_dev_ms no coincide con d_dev")
    if not (isinstance(m.get("canonical_digest_algorithm"), str) and m["canonical_digest_algorithm"]):
        _fail("canonical_digest_algorithm ausente")
    rng = m.get("range")
    if not (isinstance(rng, dict) and _is_int(rng.get("last_open_time_ms"))):
        _fail("range.last_open_time_ms ausente")
    if kind == KIND_DEVELOPMENT:
        if set(files) != {"train_val"}:
            _fail(f"una snapshot de desarrollo solo contiene train_val, no {sorted(files)}")
        if m.get("window_id") is not None:
            _fail("window_id debe ser null en una snapshot de desarrollo")
        _check_file("train_val", files["train_val"])
        _check_policy(m, kind)
        cuts = m.get("cuts_ms")
        if not (isinstance(cuts, dict) and _is_int(cuts.get("train_end")) and cuts["train_end"] < d_dev_ms
                and _is_int(rng.get("start_ms")) and rng["start_ms"] < cuts["train_end"]):
            _fail("cuts_ms.train_end ausente o fuera de [range.start_ms, d_dev)")
        if m.get("file_modes") != {"train_val": "0o444"}:
            _fail("file_modes de desarrollo debe ser {train_val: 0o444}")
        return m
    wid = m.get("window_id")
    if not (isinstance(wid, str) and WINDOW_ID.fullmatch(wid)):
        _fail(f"window_id no válido: {wid!r} (EXP-NNNN/OOS|LOCKBOX)")
    part = wid.rsplit("/", 1)[1].lower()
    if set(files) != {"context", part}:
        _fail(f"una snapshot de evaluación {wid} contiene exactamente context y {part}, no {sorted(files)}")
    for name in ("context", part):
        _check_file(name, files[name])
    _check_policy(m, kind)
    win = m.get("window")
    if not (isinstance(win, dict) and _is_int(win.get("start_ms")) and _is_int(win.get("end_exclusive_ms"))
            and d_dev_ms <= win["start_ms"] < win["end_exclusive_ms"]):
        _fail("window.start_ms/end_exclusive_ms ausentes o fuera de orden (d_dev ≤ inicio < fin)")
    if m.get("context_start_ms") != d_dev_ms:
        _fail("el primer open_time del context debe ser D_dev")
    ref = m.get("development_snapshot")
    if not (isinstance(ref, dict) and valid_snapshot_id(ref.get("snapshot_id"))
            and isinstance(ref.get("train_val_sha256"), str) and SHA256_HEX.fullmatch(ref["train_val_sha256"])):
        _fail("development_snapshot debe citar snapshot_id y train_val_sha256")
    if m.get("file_modes") != {"context": "0o000", part: "0o000"}:
        _fail("file_modes de evaluación debe ser 0o000 para context y la partición")
    return m


def load_manifest(manifest_path: Path) -> dict:
    return validate_manifest(json.loads(Path(manifest_path).read_text()))


def load_manifest_with_sha(manifest_path: Path) -> tuple[dict, str]:
    """Manifiesto validado y SHA-256 de los MISMOS bytes (una sola lectura por descriptor). Es el `manifest_sha256`
    que liga el preregistro (REQ-G-103, CR-026 §B.9.5): cubre el manifiesto completo, política y evidencia incluidas."""
    raw = Path(manifest_path).read_bytes()                  # una sola lectura; mismo comportamiento de errores que `load_manifest`
    try:
        return validate_manifest(json.loads(raw)), hashlib.sha256(raw).hexdigest()
    except ValueError as exc:
        raise SnapshotError(f"manifiesto no legible: {exc}") from exc


def exclusion_binding(manifest: dict) -> dict:
    """Campos de la política que registra y liga el preregistro (REQ-G-103): `policy_id`, `allowlist_sha256`,
    `exclusions_digest` y, por intervalo, `original_gaps`, `excluded_early_close` y `nan_slots` de `train_val`."""
    try:
        pol, per = manifest["exclusion_policy"], manifest["files"]["train_val"]["per_interval"]
        return {"policy_id": pol["policy_id"], "allowlist_sha256": pol["allowlist_sha256"],
                "exclusions_digest": pol["exclusions_digest"],
                "counts": {iv: {k: per[iv][k] for k in ("original_gaps", "excluded_early_close", "nan_slots")}
                           for iv in SNAPSHOT_INTERVALS}}
    except (KeyError, TypeError) as exc:
        raise SnapshotError(f"el manifiesto no contiene la política de exclusión o sus contadores: {exc!r}") from exc


def _check_exclusion_slots(m: dict, frame: pd.DataFrame) -> None:
    """§B.9.4: cada exclusión es una ranura NaN (cinco campos) de `train_val` con su `close_time` esperado, y el
    número de ranuras NaN de cada intervalo coincide con `nan_slots` del manifiesto."""
    per = m["files"]["train_val"]["per_interval"]
    for iv in SNAPSHOT_INTERVALS:
        sel = frame[frame["interval"] == iv]
        if int(sel["close"].isna().sum()) != per[iv]["nan_slots"] or len(sel) != per[iv]["rows"]:
            raise SnapshotError(f"train_val: filas o ranuras NaN de {iv} no coinciden con el manifiesto")
    by_key = {(r.interval, int(r.open_time)): r for r in frame.itertuples(index=False)}
    for e in m["exclusion_policy"]["exclusions"]:
        r = by_key.get((e["interval"], e["open_time"]))
        if r is None or int(r.close_time) != e["expected_close_time"] or not all(pd.isna(getattr(r, c)) for c in _OHLCV):
            raise SnapshotError(f"train_val: la exclusión {e['interval']} {e['open_time']} no es una ranura NaN verificada")


def verify_snapshot(manifest_path: Path, data_root: Path) -> dict[str, str]:
    """Verificación por `kind` (TC-ML-015).

    - development: comprueba el sellado (sin archivos sellados) y recalcula el SHA-256 de
      `train_val`; falla si difiere del manifiesto.
    - evaluation: solo comprueba el sellado de `context` y la partición (SealingError si no es
      efectivo); NO lee ni hashea archivos sellados, porque hashearlos es leerlos. Su SHA-256 se
      verifica dentro de `PartitionLoader.load_final`, con autorización y consumo (QA3-06)."""
    m = load_manifest(manifest_path)
    data_dir = Path(data_root) / m["snapshot_id"]
    enforce_sealing(data_dir, m["files"])
    if m["kind"] == KIND_EVALUATION:
        return {}
    info = m["files"]["train_val"]
    # D4-HARDENING L1: una sola lectura de bytes; se verifica el SHA-256 y se parsean esos mismos bytes
    # (sin segunda apertura del archivo: sin ventana TOCTOU). Un hash distinto falla antes de parsear.
    try:
        data = open_regular_file(data_dir / info["file"], SnapshotError)
    except SnapshotError as exc:
        raise SnapshotError(f"train_val: no se pudo leer: {exc}") from exc
    actual = hashlib.sha256(data).hexdigest()
    if actual != info["sha256"]:
        raise SnapshotError(f"train_val: SHA-256 {actual} ≠ manifiesto {info['sha256']}")
    try:                                                   # D4-FINITE-FIX: integridad de filas (solo desarrollo)
        frame = pq.read_table(pyarrow.BufferReader(data)).to_pandas()
    except Exception as exc:
        raise SnapshotError(f"train_val: no se pudo leer para la verificación de filas: {exc}") from exc
    check_row_integrity(frame, "train_val")
    _check_exclusion_slots(m, frame)
    return {"train_val": actual}
