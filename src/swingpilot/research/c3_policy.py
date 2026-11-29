"""Exclusión controlada C3_EARLY_CLOSE_DEV_ALLOWLIST_V1 (CR-026, DEC-027; contrato v1.14; CR026-IMPL-A).

Excepción ESTRECHA a la construcción de la snapshot de DESARROLLO D4 autorizada; no relaja la validación de
`Candle` (estricta por defecto, `market_data.candles.candle_violations` es la única fuente de predicados).
Una fila rechazada por `Candle` es elegible solo si cumple E1–E8 (CR-026 §C):

- E1 autorización D4 de desarrollo: un `C3Authorization` (solo lo crea el punto de entrada D4 real tras `--confirm` y la
  referencia de autorización); `build_snapshot` solo construye `kind: development`.
- E2 intervalo soportado, `open_time` alineado y único; E3 estructura cruda y OHLCV finito (también parcial);
- E4 vela cerrada según la hora del servidor (`expected_close_time <= server_ms`, CR-026 §C; solo en esta política:
  `Candle.is_closed` y LIVE conservan `close_time < server_ms`);
- E5 el ÚNICO fallo es `CLOSE_TIME_MISMATCH` (= C3); E6 `open_time ≤ reported_close < expected_close`;
- E7 ni primera ni última ranura esperada (borde / última vela requerida); solo desarrollo;
- E8 coincidencia exacta de los seis campos con la lista permitida (el conjunto completo debe coincidir:
  nueva, ausente, cambiada, duplicada o inesperada → fallo cerrado; los conteos solos no autorizan).

No se sustituye `close_time`, no se interpola ni se sintetiza: la fila excluida es una ranura NaN explícita.
La certificación independiente de la lista es requisito de CR026-QA (no realizada).
"""
import hashlib
import json
import struct
from dataclasses import dataclass
from pathlib import Path

from swingpilot.market_data.candles import CLOSE_TIME_MISMATCH, Candle, CandleError, candle_violations, interval_ms

POLICY_NONE = "NONE"
POLICY_C3 = "C3_EARLY_CLOSE_DEV_ALLOWLIST_V1"
POLICY_IDS = (POLICY_NONE, POLICY_C3)
REASON_CODE = "C3_EARLY_CLOSE"
# Constantes del contrato (api_contracts.md §B.9.3): no se toman nunca del manifiesto. Las pruebas las
# sustituyen con monkeypatch (mecanismo solo de pruebas; ningún parámetro de producción las anula).
ALLOWLIST_SHA256 = "0f251a400f1535ed483032d098865f4c937a5f0fa1d31d513482203de973c3dd"
CAPS = {"1d": 1, "4h": 21, "1h": 14}
ALLOWLIST_PATH = Path(__file__).resolve().parents[3] / "implementation" / "d4_profile_c3_allowlist_candidate.jsonl"
ALLOWLIST_FIELDS = ("interval", "open_time", "reported_close_time", "expected_close_time", "deviation_ms", "reason_code")
EXCLUSION_FIELDS = ALLOWLIST_FIELDS + ("raw_row_sha256",)
EMPTY_EXCLUSIONS_DIGEST = hashlib.sha256(b"").hexdigest()      # lista vacía serializada = "" (e3b0c442…)
_INTERVALS = ("1d", "4h", "1h")


class C3PolicyError(ValueError):
    """Fallo cerrado de la política (`snapshot` lo envuelve en SnapshotError)."""


@dataclass(frozen=True)
class C3Authorization:
    """E1: autorización D4 de desarrollo. Solo el punto de entrada D4 real la crea (tras --confirm y referencia)."""
    authorization_ref: str

    def __post_init__(self):
        if not (isinstance(self.authorization_ref, str) and self.authorization_ref.strip()):
            raise C3PolicyError("E1: falta la referencia de autorización D4")


def _is_int(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def _order_key(rec: dict) -> tuple[int, int]:
    return (interval_ms(rec["interval"]), rec["open_time"])


def canonical_lines(records: list[dict], fields: tuple[str, ...]) -> bytes:
    """JSON de claves ordenadas, separadores (",", ":"), solo ASCII, `\\n` por línea, UTF-8."""
    return b"".join(json.dumps({k: r[k] for k in fields}, sort_keys=True, separators=(",", ":"),
                               ensure_ascii=True).encode("ascii") + b"\n" for r in records)


def check_allow_record(rec, *, with_hash: bool = False) -> None:
    """Estructura, tipos y coherencia temporal de un registro (lista permitida o exclusión)."""
    fields = EXCLUSION_FIELDS if with_hash else ALLOWLIST_FIELDS
    if not isinstance(rec, dict) or set(rec) != set(fields):
        raise C3PolicyError(f"registro con claves distintas de {sorted(fields)}")
    iv = rec["interval"]
    if iv not in _INTERVALS:
        raise C3PolicyError(f"intervalo inesperado: {iv!r}")
    for k in ("open_time", "reported_close_time", "expected_close_time", "deviation_ms"):
        if not _is_int(rec[k]):
            raise C3PolicyError(f"{k} debe ser un entero: {rec[k]!r}")
    step = interval_ms(iv)
    if rec["open_time"] % step:
        raise C3PolicyError(f"open_time {rec['open_time']} no alineado a {iv}")
    if rec["expected_close_time"] != rec["open_time"] + step - 1:
        raise C3PolicyError(f"expected_close_time incorrecto para {iv} {rec['open_time']}")
    if rec["deviation_ms"] != rec["reported_close_time"] - rec["expected_close_time"]:
        raise C3PolicyError(f"deviation_ms incorrecto para {iv} {rec['open_time']}")
    if not rec["open_time"] <= rec["reported_close_time"] < rec["expected_close_time"]:      # E6
        raise C3PolicyError(f"E6: open_time ≤ reported_close_time < expected_close_time no se cumple ({iv} {rec['open_time']})")
    if rec["reason_code"] != REASON_CODE:
        raise C3PolicyError(f"reason_code ≠ {REASON_CODE}: {rec['reason_code']!r}")
    if with_hash:
        h = rec["raw_row_sha256"]
        if not (isinstance(h, str) and len(h) == 64 and all(c in "0123456789abcdef" for c in h)):
            raise C3PolicyError("raw_row_sha256 no es SHA-256 hexadecimal en minúsculas")


def check_record_set(records: list[dict], *, with_hash: bool = False, exact_caps: bool = True) -> None:
    """Orden canónico, unicidad (interval, open_time) y topes por intervalo."""
    for r in records:
        check_allow_record(r, with_hash=with_hash)
    keys = [_order_key(r) for r in records]
    if len(set(keys)) != len(keys):
        raise C3PolicyError("registro duplicado por (interval, open_time)")
    if keys != sorted(keys):
        raise C3PolicyError("registros fuera del orden canónico (ms del intervalo, open_time)")
    for iv in _INTERVALS:
        n = sum(1 for r in records if r["interval"] == iv)
        if n > CAPS[iv] or (exact_caps and n != CAPS[iv]):
            raise C3PolicyError(f"tope por intervalo incumplido: {iv} tiene {n}, aprobado {CAPS[iv]}")


def parse_allowlist(data: bytes) -> list[dict]:
    """Verifica digest (contra la constante del contrato), serialización canónica y contenido."""
    digest = hashlib.sha256(data).hexdigest()
    if digest != ALLOWLIST_SHA256:
        raise C3PolicyError(f"SHA-256 de la lista permitida {digest} ≠ constante aprobada {ALLOWLIST_SHA256}")
    try:
        text = data.decode("utf-8")
        records = [json.loads(line) for line in text.split("\n")[:-1]] if text.endswith("\n") else None
    except (UnicodeDecodeError, ValueError) as exc:
        raise C3PolicyError(f"lista permitida ilegible: {exc}") from exc
    if records is None:
        raise C3PolicyError("lista permitida sin salto de línea final")
    check_record_set(records)
    if canonical_lines(records, ALLOWLIST_FIELDS) != data:
        raise C3PolicyError("la lista permitida no está en la serialización canónica")
    return records


def load_allowlist() -> list[dict]:
    """Lee la lista aprobada por descriptor (lectura única) y la verifica antes de usar ningún registro."""
    from .snapshot import SnapshotError, open_regular_file
    try:
        data = open_regular_file(ALLOWLIST_PATH, SnapshotError)
    except SnapshotError as exc:
        raise C3PolicyError(f"lista permitida no legible: {exc}") from exc
    return parse_allowlist(data)


def exclusions_digest(exclusions: list[dict]) -> str:
    """SHA-256 de la serialización canónica de las exclusiones (incluye raw_row_sha256)."""
    return hashlib.sha256(canonical_lines(exclusions, EXCLUSION_FIELDS)).hexdigest()


def raw_row_digest(interval: str, open_time: int, close_time: int, o: float, h: float, l: float, c: float, v: float) -> str:
    """SHA-256 `canonical-content-v1` de la fila CRUDA observada (longitud + intervalo ASCII + open_time,
    close_time reportado, OHLCV como binary64 big-endian). Exige OHLCV finito; solo de filas reales."""
    from .snapshot import _pack_timestamp
    vals = (o, h, l, c, v)
    if not all(isinstance(x, float) and x == x and x not in (float("inf"), float("-inf")) for x in vals):
        raise C3PolicyError("raw_row_sha256: OHLCV debe ser finito")
    buf = bytes([len(interval)]) + interval.encode("ascii")
    buf += _pack_timestamp(open_time, "open_time") + _pack_timestamp(close_time, "close_time")
    buf += b"".join(struct.pack(">d", x) for x in vals)
    return hashlib.sha256(buf).hexdigest()


def partition_rows(interval: str, raw_rows: list, *, server_ms: int, end_open: int, allow_by_key: dict) -> tuple[list[Candle], list[dict]]:
    """Separa las filas crudas de un intervalo en velas válidas y exclusiones elegibles (E1–E8 por fila).

    `allow_by_key`: {(interval, open_time): registro} de la lista verificada. Toda fila inválida que no sea una
    exclusión elegible aborta (C3PolicyError). No se corrige ningún `close_time`."""
    candles: list[Candle] = []
    excluded: list[dict] = []
    prev_open = None
    first_open = int(raw_rows[0][0]) if raw_rows else None
    for row in raw_rows:
        try:                                                     # E3: estructura cruda y campos numéricos
            if not isinstance(row, (list, tuple)) or len(row) < 7:
                raise ValueError("fila con formato inesperado")
            t, close = int(row[0]), int(row[6])
            o, h, l, c, v = (float(x) for x in row[1:6])
        except (TypeError, ValueError, CandleError) as exc:
            raise C3PolicyError(f"E3: fila cruda no válida: {exc}") from exc
        if prev_open is not None and t <= prev_open:             # E2: unicidad y orden
            raise C3PolicyError(f"E2: open_time duplicado o desordenado ({interval} {t})")
        prev_open = t
        violations = candle_violations(interval, t, close, o, h, l, c, v)
        if not violations:
            candle = Candle(interval, t, close, o, h, l, c, v)
            if candle.is_closed(server_ms):                      # velas en formación: como `closed_only`
                candles.append(candle)
            continue
        codes = [code for code, _ in violations]
        if codes != [CLOSE_TIME_MISMATCH]:                       # E2/E3/E5: cualquier otro fallo o fallo múltiple
            raise C3PolicyError(f"E5: {interval} {t}: fallos {codes}, no es un único C3_EARLY_CLOSE")
        step = interval_ms(interval)
        expected = t + step - 1
        if not t <= close < expected:                            # E6 (cierre posterior o anterior al apertura rechazan)
            raise C3PolicyError(f"E6: {interval} {t}: close_time {close} fuera de [open_time, {expected})")
        if not expected <= server_ms:                            # E4 (CR-026 §C: cierre esperado ≤ hora del servidor)
            raise C3PolicyError(f"E4: {interval} {t}: la vela no está cerrada según la hora del servidor")
        if t == first_open or t == end_open:                     # E7
            raise C3PolicyError(f"E7: {interval} {t}: exclusión de borde o de la última vela requerida")
        rec = {"interval": interval, "open_time": t, "reported_close_time": close, "expected_close_time": expected,
               "deviation_ms": close - expected, "reason_code": REASON_CODE}
        if allow_by_key.get((interval, t)) != rec:               # E8: coincidencia exacta de los seis campos
            raise C3PolicyError(f"E8: {interval} {t}: anomalía C3 no autorizada o distinta de la lista permitida")
        excluded.append({**rec, "raw_row_sha256": raw_row_digest(interval, t, close, o, h, l, c, v)})
    return candles, excluded


def verify_exact_set(observed: list[dict], allowlist: list[dict]) -> list[dict]:
    """Igualdad exacta (seis campos) entre el conjunto observado y la lista aprobada; devuelve el observado ordenado.
    Los conteos por intervalo son condición adicional, nunca sustituto."""
    observed = sorted(observed, key=_order_key)
    check_record_set(observed, with_hash=True, exact_caps=False)
    seen = [{k: r[k] for k in ALLOWLIST_FIELDS} for r in observed]
    if seen != list(allowlist):
        missing = [r for r in allowlist if r not in seen]
        extra = [r for r in seen if r not in allowlist]
        raise C3PolicyError(f"el conjunto observado no coincide con la lista permitida (ausentes {len(missing)}, "
                            f"no autorizados {len(extra)})")
    return observed


def validate_policy_object(policy, kind: str, per_interval_excluded: dict[str, int]) -> None:
    """Validación del objeto `exclusion_policy` del manifiesto 2.1.0 (api_contracts.md §B.9.3–B.9.4)."""
    if not (isinstance(policy, dict) and set(policy) == {"policy_id", "allowlist_sha256", "exclusions_digest", "exclusions"}):
        raise C3PolicyError("exclusion_policy: claves distintas de las exactas")
    pid, excl = policy["policy_id"], policy["exclusions"]
    if pid not in POLICY_IDS or not isinstance(pid, str):
        raise C3PolicyError(f"policy_id no admitido: {pid!r}")
    if not isinstance(excl, list):
        raise C3PolicyError("exclusions debe ser una lista")
    if pid == POLICY_NONE:
        if policy["allowlist_sha256"] is not None or excl or policy["exclusions_digest"] != EMPTY_EXCLUSIONS_DIGEST:
            raise C3PolicyError("política NONE: allowlist_sha256 debe ser null, exclusions vacía y digest el de la lista vacía")
        if any(per_interval_excluded.values()):
            raise C3PolicyError("política NONE con excluded_early_close ≠ 0")
        return
    if kind != "development":
        raise C3PolicyError("la política C3 solo se admite en snapshots de desarrollo")
    if policy["allowlist_sha256"] != ALLOWLIST_SHA256:             # constante del contrato, no del manifiesto
        raise C3PolicyError("allowlist_sha256 distinto de la constante del contrato")
    verify_exact_set(excl, load_allowlist())
    if policy["exclusions_digest"] != exclusions_digest(excl):
        raise C3PolicyError("exclusions_digest no coincide con las exclusiones")
    for iv in _INTERVALS:
        if sum(1 for r in excl if r["interval"] == iv) != per_interval_excluded[iv]:
            raise C3PolicyError(f"excluded_early_close de {iv} no coincide con las exclusiones")
