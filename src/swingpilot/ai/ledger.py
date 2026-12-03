"""Libro propio de corridas reales con LLM de IMPL-3 (FEAT-022 AC-022-6; DEC-017 Q47; DEC-035 §2 y anexo).

- Corridas reales solo a petición explícita del propietario POR CORRIDA, nunca automáticas: cada corrida exige
  una línea exacta `AUTORIZA: CORRIDA-LLM <run_ref>` en un archivo `DEC-NNN*.md` de docs/decisions, y cada
  `run_ref` se consume una sola vez (tabla `llm_runs`, clave primaria). Sin autorización no se construye el
  cliente ni se toca la red.
- Tope incremental ACUMULADO durante toda la vida del libro (no se reinicia por corrida; DEC-035 anexo p.2):
  aviso a USD 0.40 (una sola vez) y bloqueo a USD 0.50, ambos sobre gasto liquidado MÁS reservas abiertas
  (anexo p.3).
- Reserva atómica por ciclo ANTES de la Fase 3 (`reserve_cycle`, `BEGIN IMMEDIATE`: atómica entre hilos y
  procesos) por el peor caso (`worst_case_cycle_usd`): las 3 llamadas paralelas de la Fase 3 y la síntesis,
  cada una con 1 reintento, con el tope de salida de 8000 tokens de las corridas controladas (anexo p.1). Si no
  cabe, el ciclo no empieza (Fail-Closed). También exige margen mensual (`AIBudget.monthly_headroom_usd`,
  anexo p.4); el tope mensual de USD 5 sigue aplicándose además por llamada (`AIBudget.try_reserve`).
- `CycleReservation` es el `budget` del adaptador durante el ciclo: cada llamada debe caber en lo que queda de
  la reserva del ciclo (si no, no se envía) y en el tope mensual; su costo real se liquida en `AIBudget` y en
  este libro. Al cerrar, lo no usado se libera (registro CLOSE).
- Append-only (triggers que impiden UPDATE/DELETE); importes en nano-USD enteros redondeados hacia arriba.
  Una reserva sin CLOSE (p. ej., caída del proceso) sigue contando como comprometida tras reiniciar. Única vía
  de recuperación (`release_orphan`, nunca automática): línea exacta `AUTORIZA: LIBERAR-RESERVA <run_ref>` del
  propietario, de un solo uso; liquida la reserva contra las filas reales de `ai_usage` de esa corrida y escribe
  CLOSE.
- Cota de entrada de la síntesis (F1 de la QA de AC-022-6, decisión del Lead): las salidas de la Fase 3 que
  van dentro de la entrada de la síntesis se acotan en TOKENS por los `output_tokens` MEDIDOS de cada llamada
  de la Fase 3 × `RESERIALIZATION_FACTOR` (5/4 = 1.25, reserialización y escapes) + sobre fijo; el resto (prompt,
  esquema, contexto) sigue a 1 token por byte. `worst_case_cycle_usd` usa la misma fórmula con 8000 × 1.25.
- Modelos y effort sin cambios (AC-022-7): el libro no los fija; solo el tope de salida de las corridas.
"""
import json
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from swingpilot.contracts.agents import body_schema

from .budget import AIBudget, call_cost_usd
from .prompts import PROMPTS
from .provider import AGENT_MODELS, CLIENT_TIMEOUT_SECONDS, CYCLE_DEADLINE_SECONDS

LEDGER_CAP_USD = 0.50
LEDGER_WARNING_USD = 0.40
GATED_MAX_TOKENS = 8000            # DEC-035 anexo p.1: solo en corridas reales controladas por el libro
ATTEMPTS_PER_CALL = 2              # 1 llamada + 1 reintento (REQ-G-034)
PHASE3 = ("market_analyst", "macro_analyst", "strategy_analyst")
SYNTHESIS = "decision_synthesis"
REQUEST_MARGIN_TOKENS = 2000       # margen de formato de petición (= provider._max_input_tokens)
ENVELOPE_MARGIN_BYTES = 2000       # campos deterministas que el orquestador añade a cada entrada/salida
RESERIALIZATION_FACTOR = (5, 4)    # F1: × 1.25 (num, den) a la salida de la Fase 3 reserializada en la síntesis
NANO = 1_000_000_000
# F4: ventana de una corrida desde su RESERVE. Ninguna llamada del ciclo puede empezar después del límite del ciclo
# ni durar más que el timeout del cliente; el margen cubre la escritura de la liquidación. Antes de que venza, la
# reserva puede estar viva y no se libera; las filas de `ai_usage` fuera de ella nunca se atribuyen a la corrida.
ORPHAN_MARGIN_SECONDS = 60.0
ORPHAN_WINDOW_SECONDS = CYCLE_DEADLINE_SECONDS + CLIENT_TIMEOUT_SECONDS + ORPHAN_MARGIN_SECONDS
REPO_DECISIONS_DIR = Path(__file__).resolve().parents[3] / "docs" / "decisions"
_DECISION_NAME = re.compile(r"DEC-[0-9]{3}[A-Za-z0-9_.-]*\.md")
_RUN_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
_AUTH_LINE = re.compile(r"AUTORIZA: CORRIDA-LLM ([A-Za-z0-9][A-Za-z0-9_.-]{0,63})")
_RELEASE_LINE = re.compile(r"AUTORIZA: LIBERAR-RESERVA ([A-Za-z0-9][A-Za-z0-9_.-]{0,63})")

_DDL = """
CREATE TABLE IF NOT EXISTS llm_runs (
    run_ref TEXT PRIMARY KEY, decision_file TEXT NOT NULL, authorized_at_utc TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS llm_ledger (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, at_utc TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('RESERVE', 'PENDING', 'CALL', 'VOID', 'OVERRUN', 'CLOSE')),
    cycle_id TEXT NOT NULL, run_ref TEXT NOT NULL, agent TEXT, model TEXT,
    input_tokens INTEGER, output_tokens INTEGER, estimated INTEGER NOT NULL DEFAULT 0, call_id TEXT,
    amount_nano INTEGER NOT NULL CHECK (amount_nano >= 0));
CREATE UNIQUE INDEX IF NOT EXISTS llm_ledger_one_reserve ON llm_ledger(cycle_id) WHERE kind = 'RESERVE';
CREATE UNIQUE INDEX IF NOT EXISTS llm_ledger_one_close ON llm_ledger(cycle_id) WHERE kind = 'CLOSE';
CREATE TABLE IF NOT EXISTS llm_releases (
    run_ref TEXT PRIMARY KEY, decision_file TEXT NOT NULL, released_at_utc TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS llm_releases_no_update BEFORE UPDATE ON llm_releases
BEGIN SELECT RAISE(ABORT, 'llm_releases es inmutable'); END;
CREATE TRIGGER IF NOT EXISTS llm_releases_no_delete BEFORE DELETE ON llm_releases
BEGIN SELECT RAISE(ABORT, 'llm_releases es inmutable'); END;
CREATE TABLE IF NOT EXISTS llm_ledger_warning (id INTEGER PRIMARY KEY CHECK (id = 1), sent_at_utc TEXT NOT NULL,
    committed_nano INTEGER NOT NULL);
CREATE TRIGGER IF NOT EXISTS llm_runs_no_update BEFORE UPDATE ON llm_runs
BEGIN SELECT RAISE(ABORT, 'llm_runs es inmutable'); END;
CREATE TRIGGER IF NOT EXISTS llm_runs_no_delete BEFORE DELETE ON llm_runs
BEGIN SELECT RAISE(ABORT, 'llm_runs es inmutable'); END;
CREATE TRIGGER IF NOT EXISTS llm_ledger_no_update BEFORE UPDATE ON llm_ledger
BEGIN SELECT RAISE(ABORT, 'llm_ledger es inmutable'); END;
CREATE TRIGGER IF NOT EXISTS llm_ledger_no_delete BEFORE DELETE ON llm_ledger
BEGIN SELECT RAISE(ABORT, 'llm_ledger es inmutable'); END;
CREATE TRIGGER IF NOT EXISTS llm_ledger_warning_no_update BEFORE UPDATE ON llm_ledger_warning
BEGIN SELECT RAISE(ABORT, 'llm_ledger_warning es inmutable'); END;
CREATE TRIGGER IF NOT EXISTS llm_ledger_warning_no_delete BEFORE DELETE ON llm_ledger_warning
BEGIN SELECT RAISE(ABORT, 'llm_ledger_warning es inmutable'); END;
"""


class LedgerRefused(RuntimeError):
    """La corrida o la reserva no procede; nada se envía al LLM. `code` es el motivo estructurado."""

    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code


def to_nano(usd: float) -> int:
    """USD → nano-USD enteros, redondeando hacia arriba (conservador)."""
    if isinstance(usd, bool) or not isinstance(usd, (int, float)) or usd != usd or not 0 <= usd < float("inf"):
        raise ValueError(f"importe no válido: {usd!r}")
    v = round(usd * NANO, 6)
    n = int(v)
    return n + 1 if n < v else n


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _parse_utc(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def _bytes(obj) -> int:
    return len((obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False)).encode("utf-8"))


def _fixed_tokens(agent: str) -> int:
    return _bytes(PROMPTS[agent].text) + _bytes(body_schema(agent)) + REQUEST_MARGIN_TOKENS


def worst_case_cycle_usd(request: dict, phase2: list[dict], *, max_tokens: int = GATED_MAX_TOKENS) -> float:
    """Peor caso de un ciclo (DEC-035 anexo p.1), con la misma cota de entrada que el adaptador (1 token por
    byte UTF-8 + margen):
    - Fase 3 (×3, cada una ×2 intentos): prompt + esquema + TODO el payload de la petición y de la Fase 2 (cota
      superior del contexto mínimo que recibe cada agente) + sobre; salida `max_tokens`.
    - Síntesis (×2 intentos): prompt + esquema + payloads de la Fase 2 + sobres + 3 × (`max_tokens` ×
      `RESERIALIZATION_FACTOR`) tokens (salidas de la Fase 3, misma fórmula que `synthesis_input_bound`);
      salida `max_tokens`. Así es cota superior de toda reserva por llamada, reintento incluido.
    El ciclo nunca gasta más que lo reservado: cada llamada se comprueba además contra lo que queda
    (`CycleReservation.try_reserve`)."""
    ctx = _bytes(request.get("payload", {})) + _bytes([m.get("payload") for m in phase2]) + ENVELOPE_MARGIN_BYTES
    total = 0.0
    for a in PHASE3:
        total += ATTEMPTS_PER_CALL * call_cost_usd(AGENT_MODELS[a], _fixed_tokens(a) + ctx, max_tokens)
    syn_in = (_fixed_tokens(SYNTHESIS) + _bytes([m.get("payload") for m in phase2]) + ENVELOPE_MARGIN_BYTES
              + len(PHASE3) * (_phase3_tokens(max_tokens) + ENVELOPE_MARGIN_BYTES))
    total += ATTEMPTS_PER_CALL * call_cost_usd(AGENT_MODELS[SYNTHESIS], syn_in, max_tokens)
    return total


def _phase3_tokens(output_tokens: int) -> int:
    """Cota en tokens de una salida de la Fase 3 reserializada en la entrada de la síntesis."""
    num, den = RESERIALIZATION_FACTOR
    return -(-output_tokens * num // den)             # techo entero, sin coma flotante


def synthesis_input_bound(system: str, user_content: str, schema: dict,
                          phase3_output_tokens: dict[str, int]) -> int | None:
    """Cota de tokens de entrada de la síntesis (F1): prompt, esquema y todo el contenido salvo las salidas de
    la Fase 3 a 1 token/byte + margen de petición; cada salida de la Fase 3, por sus `output_tokens` medidos ×
    1.25 o, si es mayor, más los bytes de separador que inserta la reserialización del orquestador (F3), +
    sobre fijo. None (→ cota por bytes del adaptador) si falta una medida o el contenido no tiene la
    forma esperada: nunca se subestima."""
    try:
        data = json.loads(user_content)
        inputs = data["context"]["inputs"]
        if set(inputs) != set(PHASE3):
            return None
        tokens = [phase3_output_tokens[a] for a in PHASE3]
    except (ValueError, KeyError, TypeError):
        return None
    if any(isinstance(t, bool) or not isinstance(t, int) or t < 0 for t in tokens):
        return None
    outputs = [inputs[a] for a in PHASE3]
    data["context"]["inputs"] = {}
    static = _bytes(system) + _bytes(json.dumps(data, ensure_ascii=False)) + _bytes(schema) + REQUEST_MARGIN_TOKENS
    return static + sum(max(_phase3_tokens(t), t + separator_bytes(o)) + ENVELOPE_MARGIN_BYTES
                        for t, o in zip(tokens, outputs))


def separator_bytes(obj, original_bytes: int | None = None) -> int:
    """Crecimiento exacto en bytes al reserializar una salida con el serializador de la síntesis
    (`json.dumps(..., ensure_ascii=False)`, orchestrator.py): max(0, reserializado − original). Cubre separadores
    y reescritura de números (1e9 → 1000000000.0) (O-D2-1). Sin el tamaño original, se toma el del JSON más
    corto que decodifica al mismo objeto (cota inferior del texto del modelo → cota superior del crecimiento)."""
    reser = len(json.dumps(obj, ensure_ascii=False).encode("utf-8"))
    if original_bytes is None:
        original_bytes = _minimal_json_bytes(obj)
    return max(0, reser - original_bytes)


def _minimal_json_bytes(obj) -> int:
    """Bytes del JSON más corto que decodifica a `obj`: compacto, y cada float en su notación más breve."""
    if isinstance(obj, dict):
        return 2 + max(len(obj) - 1, 0) + sum(_minimal_json_bytes(k) + 1 + _minimal_json_bytes(v)
                                              for k, v in obj.items())
    if isinstance(obj, list):
        return 2 + max(len(obj) - 1, 0) + sum(_minimal_json_bytes(v) for v in obj)
    if isinstance(obj, float) and obj == obj and abs(obj) != float("inf"):
        return min(len(c) for c in _float_spellings(obj))
    return len(json.dumps(obj, ensure_ascii=False).encode("utf-8"))


def _float_spellings(x: float) -> list[str]:
    """Grafías JSON válidas de `x` (repr, exponente mínimo sin ceros sobrantes, entero si es exacto)."""
    out = [repr(x)]
    for digits in range(17):
        c = f"{x:.{digits}e}"
        if float(c) == x:
            mant, exp = c.split("e")
            out.append(f"{mant}e{int(exp)}")
            break
    if x == int(x) and abs(x) < 1e17:
        out.append(str(int(x)))
    return out


def _decision_files(decisions_dir: Path):
    """Archivos de decisión válidos, con las reglas de `ExperimentRegistry._decision_text` (QA3-04/QA3R2-04):
    nombre DEC-NNN…md, dentro de docs/decisions, sin enlace simbólico, legible en UTF-8."""
    d = Path(decisions_dir)
    if d.is_symlink() or not d.is_dir():
        return
    root = d.resolve()
    for f in sorted(d.iterdir()):
        if not _DECISION_NAME.fullmatch(f.name) or f.is_symlink() or not f.is_file():
            continue
        if f.resolve().parent != root:
            continue
        try:
            yield f.name, f.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue


def _find_line(pattern: re.Pattern, run_ref: str, decisions_dir: Path) -> str | None:
    if not isinstance(run_ref, str) or not _RUN_REF.fullmatch(run_ref):
        return None
    for name, text in _decision_files(decisions_dir):
        for line in text.splitlines():               # línea exacta: sin espacios alrededor
            m = pattern.fullmatch(line)
            if m and m.group(1) == run_ref:
                return name
    return None


def find_authorization(run_ref: str, decisions_dir: Path = REPO_DECISIONS_DIR) -> str | None:
    """Nombre del archivo de decisión con la línea exacta `AUTORIZA: CORRIDA-LLM <run_ref>`, o None."""
    return _find_line(_AUTH_LINE, run_ref, decisions_dir)


def find_release_authorization(run_ref: str, decisions_dir: Path = REPO_DECISIONS_DIR) -> str | None:
    """Nombre del archivo de decisión con la línea exacta `AUTORIZA: LIBERAR-RESERVA <run_ref>`, o None."""
    return _find_line(_RELEASE_LINE, run_ref, decisions_dir)


class LLMRunLedger:
    def __init__(self, path: str | Path, *, on_warning: Callable[[float], None] | None = None):
        self._db = sqlite3.connect(str(path), timeout=30.0, isolation_level=None, check_same_thread=False)
        self._db.executescript(_DDL)
        self._lock = threading.RLock()
        self._on_warning = on_warning

    def close(self) -> None:
        self._db.close()

    # --- lectura ------------------------------------------------------------------------------
    def _committed_nano(self) -> int:
        """Gasto liquidado + parte no usada de cada reserva abierta (sin CLOSE)."""
        settled = self._db.execute("SELECT COALESCE(SUM(amount_nano),0) FROM llm_ledger WHERE kind='CALL'").fetchone()[0]
        open_rem = self._db.execute(
            "SELECT COALESCE(SUM(MAX(r.amount_nano - COALESCE((SELECT SUM(c.amount_nano) FROM llm_ledger c "
            "WHERE c.kind='CALL' AND c.cycle_id=r.cycle_id),0), 0)),0) FROM llm_ledger r WHERE r.kind='RESERVE' "
            "AND NOT EXISTS (SELECT 1 FROM llm_ledger x WHERE x.kind='CLOSE' AND x.cycle_id=r.cycle_id)").fetchone()[0]
        return int(settled) + int(open_rem)

    def committed_usd(self) -> float:
        with self._lock:
            return self._committed_nano() / NANO

    def settled_usd(self) -> float:
        with self._lock:
            return self._db.execute("SELECT COALESCE(SUM(amount_nano),0) FROM llm_ledger WHERE kind='CALL'"
                                    ).fetchone()[0] / NANO

    def warning_sent(self) -> bool:
        with self._lock:
            return self._db.execute("SELECT 1 FROM llm_ledger_warning").fetchone() is not None

    def events(self) -> list[dict]:
        with self._lock:
            cur = self._db.execute("SELECT * FROM llm_ledger ORDER BY seq")
            cols = [c[0] for c in cur.description]
            return [dict(zip(cols, r)) for r in cur.fetchall()]

    # --- autorización por corrida ----------------------------------------------------------------
    def consume_authorization(self, run_ref: str, decisions_dir: Path = REPO_DECISIONS_DIR) -> str:
        """Verifica la petición explícita del propietario y la consume (una corrida por `run_ref`)."""
        dec = find_authorization(run_ref, decisions_dir)
        if dec is None:
            raise LedgerRefused("LLM_RUN_NOT_AUTHORIZED",
                                f"falta la línea «AUTORIZA: CORRIDA-LLM {run_ref}» en docs/decisions")
        with self._lock:
            try:
                self._db.execute("INSERT INTO llm_runs(run_ref, decision_file, authorized_at_utc) VALUES (?,?,?)",
                                 (run_ref, dec, _now()))
            except sqlite3.IntegrityError as exc:
                raise LedgerRefused("LLM_RUN_ALREADY_USED", f"{run_ref} ya se usó: cada corrida exige "
                                    "una petición nueva del propietario") from exc
        return dec

    # --- recuperación de una reserva huérfana (O1) -----------------------------------------------------
    def release_orphan(self, run_ref: str, monthly: AIBudget, decisions_dir: Path = REPO_DECISIONS_DIR, *,
                       now: Callable[[], datetime] | None = None) -> dict:
        """Cierra la reserva sin CLOSE de `run_ref` (p. ej., tras una caída). Nunca automática: exige la línea
        exacta `AUTORIZA: LIBERAR-RESERVA <run_ref>` del propietario y se usa una sola vez por `run_ref`.
        - Vida (F4): se niega (`LLM_RESERVATION_MAYBE_LIVE`) hasta que vence la ventana
          [RESERVE, RESERVE + `ORPHAN_WINDOW_SECONDS`] (límite del ciclo + timeout del cliente + margen): antes,
          el ciclo puede seguir vivo.
        - Liquidación: el mayor entre lo ya liquidado (CALL) y las filas reales de `ai_usage` de los agentes del
          ciclo DENTRO de la ventana (fuera de ella nunca se atribuye nada), MÁS cada intento PENDING sin CALL ni
          VOID, cobrado a su estimación (envío en curso al caer: conservador; si además llegó a `ai_usage`,
          puede contarse dos veces, nunca de menos). La diferencia con lo liquidado se añade como CALL
          «RECOVERY»; después, CLOSE con lo no usado (≥ 0)."""
        if not isinstance(monthly, AIBudget):
            raise LedgerRefused("AI_BUDGET_REQUIRED", "la liquidación exige el registro real de ai_usage")
        dec = find_release_authorization(run_ref, decisions_dir)
        if dec is None:
            raise LedgerRefused("LLM_RELEASE_NOT_AUTHORIZED",
                                f"falta la línea «AUTORIZA: LIBERAR-RESERVA {run_ref}» en docs/decisions")
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                rows = self._db.execute(
                    "SELECT r.seq, r.cycle_id, r.at_utc, r.amount_nano FROM llm_ledger r WHERE r.kind='RESERVE' "
                    "AND r.run_ref=? AND NOT EXISTS (SELECT 1 FROM llm_ledger x WHERE x.kind='CLOSE' "
                    "AND x.cycle_id=r.cycle_id)", (run_ref,)).fetchall()
                if len(rows) != 1:
                    raise LedgerRefused("LLM_NO_ORPHAN_RESERVATION", f"{run_ref} no tiene una reserva abierta")
                seq, cycle_id, start, reserved = rows[0]
                t0 = _parse_utc(start)
                t1 = t0 + timedelta(seconds=ORPHAN_WINDOW_SECONDS)
                if (now or (lambda: datetime.now(timezone.utc)))() < t1:
                    raise LedgerRefused("LLM_RESERVATION_MAYBE_LIVE",
                                        f"la reserva de {run_ref} puede estar viva hasta {t1.isoformat()}")
                try:
                    self._db.execute("INSERT INTO llm_releases(run_ref, decision_file, released_at_utc) "
                                     "VALUES (?,?,?)", (run_ref, dec, _now()))
                except sqlite3.IntegrityError as exc:
                    raise LedgerRefused("LLM_RELEASE_ALREADY_USED", f"{run_ref} ya se liberó") from exc
                actual = sum(to_nano(c) for c in monthly.usage_cost_between(t0, t1, PHASE3 + (SYNTHESIS,)))
                recorded = self._db.execute("SELECT COALESCE(SUM(amount_nano),0) FROM llm_ledger WHERE "
                                            "kind='CALL' AND cycle_id=?", (cycle_id,)).fetchone()[0]
                pending = self._db.execute(
                    "SELECT COALESCE(SUM(p.amount_nano),0) FROM llm_ledger p WHERE p.kind='PENDING' AND p.cycle_id=? "
                    "AND NOT EXISTS (SELECT 1 FROM llm_ledger c WHERE c.kind IN ('CALL','VOID') "
                    "AND c.call_id=p.call_id)", (cycle_id,)).fetchone()[0]
                used = max(actual, recorded) + pending
                if used > recorded:
                    self._db.execute("INSERT INTO llm_ledger(at_utc,kind,cycle_id,run_ref,agent,estimated,"
                                     "amount_nano) VALUES (?,'CALL',?,?,'RECOVERY',?,?)",
                                     (_now(), cycle_id, run_ref, int(pending > 0), used - recorded))
                released = max(reserved - used, 0)
                self._db.execute("INSERT INTO llm_ledger(at_utc,kind,cycle_id,run_ref,amount_nano) "
                                 "VALUES (?,'CLOSE',?,?,?)", (_now(), cycle_id, run_ref, released))
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
        return {"run_ref": run_ref, "cycle_id": cycle_id, "decision_file": dec, "reserved_usd": reserved / NANO,
                "used_usd": used / NANO, "released_usd": released / NANO}

    # --- reserva, liquidación y cierre ---------------------------------------------------------------
    def reserve_cycle(self, cycle_id: str, run_ref: str, amount_usd: float, monthly: AIBudget) -> "CycleReservation":
        if not isinstance(monthly, AIBudget):
            raise LedgerRefused("AI_BUDGET_REQUIRED", "el tope mensual de USD 5 es obligatorio además del libro")
        amount = to_nano(amount_usd)
        warn_at = None
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")          # atómico entre hilos y procesos
            try:
                if self._db.execute("SELECT 1 FROM llm_runs WHERE run_ref=?", (run_ref,)).fetchone() is None:
                    raise LedgerRefused("LLM_RUN_NOT_AUTHORIZED", f"{run_ref} no consta como corrida autorizada")
                committed = self._committed_nano()
                if committed + amount > to_nano(LEDGER_CAP_USD):
                    raise LedgerRefused("AI_LEDGER_CAP_REACHED",
                                        f"comprometido {committed / NANO:.6f} + reserva {amount / NANO:.6f} > "
                                        f"{LEDGER_CAP_USD} USD")
                if monthly.monthly_headroom_usd() < amount / NANO:
                    raise LedgerRefused("AI_MONTHLY_HEADROOM_INSUFFICIENT",
                                        f"margen mensual insuficiente para la reserva de {amount / NANO:.6f} USD")
                self._db.execute("INSERT INTO llm_ledger(at_utc,kind,cycle_id,run_ref,amount_nano) "
                                 "VALUES (?,'RESERVE',?,?,?)", (_now(), cycle_id, run_ref, amount))
                total = committed + amount
                if total >= to_nano(LEDGER_WARNING_USD) and self._db.execute(
                        "INSERT OR IGNORE INTO llm_ledger_warning(id, sent_at_utc, committed_nano) VALUES (1,?,?)",
                        (_now(), total)).rowcount == 1:
                    warn_at = total
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
        if warn_at is not None and self._on_warning:
            self._on_warning(warn_at / NANO)
        return CycleReservation(self, monthly, cycle_id, run_ref, amount)

    def _record(self, kind, cycle_id, run_ref, amount_nano, *, agent=None, model=None, tin=None, tout=None,
                estimated=False, call_id=None) -> None:
        with self._lock:
            self._db.execute("INSERT INTO llm_ledger(at_utc,kind,cycle_id,run_ref,agent,model,input_tokens,"
                             "output_tokens,estimated,amount_nano,call_id) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                             (_now(), kind, cycle_id, run_ref, agent, model, tin, tout, int(estimated), amount_nano,
                              call_id))

    def _record_call(self, cycle_id, run_ref, agent, model, tin, tout, amount_nano, estimated, call_id=None) -> None:
        self._record("CALL", cycle_id, run_ref, amount_nano, agent=agent, model=model, tin=tin, tout=tout,
                     estimated=estimated, call_id=call_id)

    def _check_after_overrun(self) -> bool:
        """F3: tras un sobrecosto, el aviso de USD 0.40 (una vez) y el tope de USD 0.50 se reevalúan sobre lo
        comprometido. Devuelve True si se alcanzó el tope."""
        warn_at = None
        with self._lock:
            committed = self._committed_nano()
            if committed >= to_nano(LEDGER_WARNING_USD) and self._db.execute(
                    "INSERT OR IGNORE INTO llm_ledger_warning(id, sent_at_utc, committed_nano) VALUES (1,?,?)",
                    (_now(), committed)).rowcount == 1:
                warn_at = committed
        if warn_at is not None and self._on_warning:
            self._on_warning(warn_at / NANO)
        return committed >= to_nano(LEDGER_CAP_USD)

    def _record_close(self, cycle_id, run_ref, released_nano) -> None:
        with self._lock:
            self._db.execute("INSERT INTO llm_ledger(at_utc,kind,cycle_id,run_ref,amount_nano) VALUES (?,'CLOSE',?,?,?)",
                             (_now(), cycle_id, run_ref, released_nano))


class CycleReservation:
    """`budget` del adaptador durante un ciclo reservado (misma interfaz que AIBudget: try_reserve, settle,
    release). Cada llamada cabe en lo que queda de la reserva del ciclo y en el tope mensual, o no se envía."""

    def __init__(self, ledger: LLMRunLedger, monthly: AIBudget, cycle_id: str, run_ref: str, amount_nano: int):
        self._ledger, self._monthly = ledger, monthly
        self.cycle_id, self.run_ref, self.reserved_nano = cycle_id, run_ref, amount_nano
        self.used_nano = 0
        self._inflight: dict[int, tuple[int, str, int, int, str]] = {}   # rid → (nano, modelo, in, out, call_id)
        self._lock = threading.Lock()
        self.closed = False
        self.cap_reached = False          # F3: un sobrecosto alcanzó el tope: ninguna llamada más del ciclo
        self.overruns: list[dict] = []
        self.phase3_output_tokens: dict[str, int] = {}   # output_tokens medidos de la última llamada (F1)

    def input_token_bound(self, agent: str, system: str, user_content: str, schema: dict) -> int | None:
        """Cota de entrada por llamada (F1): para la síntesis, por los tokens medidos de la Fase 3; para el
        resto, None (el adaptador usa 1 token por byte)."""
        if agent != SYNTHESIS:
            return None
        with self._lock:
            measured = dict(self.phase3_output_tokens)
        return synthesis_input_bound(system, user_content, schema, measured)

    @property
    def reserved_usd(self) -> float:
        return self.reserved_nano / NANO

    @property
    def used_usd(self) -> float:
        return self.used_nano / NANO

    def try_reserve(self, model: str, max_input_tokens: int, max_output_tokens: int) -> int | None:
        est = to_nano(call_cost_usd(model, max_input_tokens, max_output_tokens))
        with self._lock:
            if self.closed or self.cap_reached:
                return None
            if self.used_nano + sum(v[0] for v in self._inflight.values()) + est > self.reserved_nano:
                return None                                   # no cabe en la reserva del ciclo: no se envía
            rid = self._monthly.try_reserve(model, max_input_tokens, max_output_tokens)
            if rid is None:
                return None                                   # tope mensual de USD 5
            call_id = uuid.uuid4().hex
            try:                                              # F4: intento persistido ANTES del envío
                self._ledger._record("PENDING", self.cycle_id, self.run_ref, est, model=model, tin=max_input_tokens,
                                     tout=max_output_tokens, estimated=True, call_id=call_id)
            except BaseException:
                self._monthly.release(rid)
                raise
            self._inflight[rid] = (est, model, max_input_tokens, max_output_tokens, call_id)
            return rid

    def settle_estimated(self, rid: int, agent: str) -> float:
        """Timeout o error de conexión (F5): el intento pudo cobrarse. Se liquida a su estimación reservada:
        fila CALL con estimated=1 aquí y fila estimada en `ai_usage`. Conservador."""
        with self._lock:
            v = self._inflight.get(rid)
        if v is None:
            self._monthly.release(rid)
            return 0.0
        est, rmodel, rin, rout, call_id = v
        self._monthly.settle_estimated(rid, agent)
        self._ledger._record_call(self.cycle_id, self.run_ref, agent, rmodel, rin, rout, est, True, call_id)
        with self._lock:
            self.used_nano += est
            self._inflight.pop(rid, None)
        return est / NANO

    def release(self, rid: int) -> None:
        """Respuesta HTTP de error (sin cobro): VOID a 0."""
        with self._lock:
            v = self._inflight.pop(rid, None)
        self._monthly.release(rid)
        if v is not None:
            self._ledger._record("VOID", self.cycle_id, self.run_ref, 0, call_id=v[4])

    def settle(self, rid: int, agent: str, model, input_tokens, output_tokens) -> float:
        with self._lock:
            est, rmodel, rin, rout, call_id = self._inflight.get(rid, (0, model, input_tokens, output_tokens, None))
        try:
            cost = self._monthly.settle(rid, agent, model, input_tokens, output_tokens)
        except (KeyError, ValueError):
            # Costo no medible: se liquida el máximo reservado para la llamada (como AIBudget) y se relanza.
            self._ledger._record_call(self.cycle_id, self.run_ref, agent, rmodel, rin, rout, est, True, call_id)
            with self._lock:
                self.used_nano += est
                self._inflight.pop(rid, None)
            raise
        amount = to_nano(cost)
        if agent in PHASE3:
            with self._lock:
                self.phase3_output_tokens[agent] = output_tokens
        self._ledger._record_call(self.cycle_id, self.run_ref, agent, model, input_tokens, output_tokens,
                                  amount, False, call_id)
        with self._lock:
            self.used_nano += amount
            self._inflight.pop(rid, None)
        if amount > est:
            # F3: el costo real superó la estimación de la llamada: se registra y se reevalúan aviso y tope.
            self._ledger._record("OVERRUN", self.cycle_id, self.run_ref, amount - est, agent=agent, model=model,
                                 tin=input_tokens, tout=output_tokens, call_id=call_id)
            self.overruns.append({"agent": agent, "estimate_usd": est / NANO, "cost_usd": amount / NANO})
            if self._ledger._check_after_overrun():
                with self._lock:
                    self.cap_reached = True
        return cost

    def close(self) -> None:
        """Libera la parte no usada (registro CLOSE). Idempotente."""
        with self._lock:
            if self.closed:
                return
            self.closed = True
            released = max(self.reserved_nano - self.used_nano, 0)
        self._ledger._record_close(self.cycle_id, self.run_ref, released)
