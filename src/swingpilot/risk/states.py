"""Estados, bloqueos y modo seguro del Risk Manager (FEAT-024; REQ-G-020..025, 027, 038; DEC-038).

- Los 8 estados de REQ-G-024 son un conjunto de causas coexistentes; ACTIVE = ninguna causa.
  Liberar una causa nunca libera otra (AC-024-1).
- MonthlyBaseline congelado por mes; primer periodo de Paper = 3,000 MXN convertidos con el
  tipo de cambio vigente, conversión auditada (DEC-038 Q49).
- MONTHLY_TRADE_LIMIT_LOCK se libera al cambiar el mes (DEC-010 Q28); LOSS_STREAK_LOCK exige
  los 4 pasos de RISK_POLICY; MONTHLY_DRAWDOWN_LOCK solo por autorización humana (REQ-G-022).
- Modo seguro al arrancar hasta confirmación del propietario (REQ-G-038, P26).
- Estado durable en SQLite; se escribe ANTES de auditar/actuar y se recupera al reiniciar.
- Reloj inyectable. Sin LLM, red, Telegram ni Binance.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Callable

from swingpilot.risk.audit import make_event
from swingpilot.risk.interfaces import StateUnverifiable

STATES = ("ACTIVE", "POSITION_OPEN", "LOSS_STREAK_LOCK", "MONTHLY_DRAWDOWN_LOCK",
          "MONTHLY_TRADE_LIMIT_LOCK", "DATA_UNAVAILABLE", "EXCHANGE_DESYNC", "MANUAL_REVIEW")
CAUSES = STATES[1:]
# Orden de prioridad del detalle PRE_PHASE3_BLOCK (REQ-G-096 (3)).
_BLOCK_ORDER = ("POSITION_OPEN", "LOSS_STREAK_LOCK", "MONTHLY_DRAWDOWN_LOCK", "MONTHLY_TRADE_LIMIT_LOCK",
                "DATA_UNAVAILABLE", "EXCHANGE_DESYNC", "MANUAL_REVIEW")
LOSS_STREAK_STEPS = ("HUMAN_SEQUENCE_REVIEW", "STRATEGY_STATE_VERIFIED", "EXECUTION_EVENTS_REVIEWED",
                     "EXPLICIT_HUMAN_AUTHORIZATION")       # RISK_POLICY «Liberación del bloqueo»
PAPER_INITIAL_CAPITAL_MXN = Decimal("3000")                 # REQ-G-010/021, DEC-038 Q49
DRAWDOWN_LIMIT_PCT = Decimal("5")
MONTHLY_TRADE_LIMIT = 8
LOSS_STREAK_LIMIT = 3

_DDL = "CREATE TABLE IF NOT EXISTS risk_state (id INTEGER PRIMARY KEY CHECK (id = 1), state_json TEXT NOT NULL);"


class RiskStateError(RuntimeError):
    pass


class RiskOwnerMismatch(RiskStateError):
    """Confirmación o liberación de un remitente distinto del propietario configurado."""


def _aware(dt) -> datetime:
    if not isinstance(dt, datetime) or dt.tzinfo is None or dt.utcoffset() is None:
        raise RiskStateError("reloj sin zona horaria: se exige datetime aware (UTC)")
    return dt


def _month(dt: datetime) -> str:
    dt = _aware(dt)
    return dt.astimezone(timezone.utc).strftime("%Y-%m")


def _iso(dt: datetime) -> str:
    dt = _aware(dt)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


_EVIDENCE_KEYS = ("verified", "timestamp_utc", "source")


def _check_evidence(evidence) -> dict:
    """Evidencia estructurada de re-verificación: qué se verificó, cuándo y de qué fuente."""
    if not isinstance(evidence, dict) or any(
            not isinstance(evidence.get(k), str) or not evidence[k].strip() for k in _EVIDENCE_KEYS):
        raise RiskStateError(f"liberación sin evidencia estructurada {_EVIDENCE_KEYS}")
    return dict(evidence)


class RiskStateMachine:
    """Implementa LockSet y MonthlyState (interfaces.py) con estado real y durable."""

    def __init__(self, db_path: str | Path, *, audit_store, clock: Callable[[], datetime], owner_id: str,
                 cancel_pending_entries: Callable[[], None] | None = None):
        """`owner_id`: propietario configurado (misma regla que FEAT-026); toda confirmación o
        liberación humana se compara con él (obligación FEAT-024 → FEAT-027)."""
        if audit_store is None:
            raise ValueError("audit_store obligatorio")
        if not isinstance(owner_id, str) or not owner_id.strip():
            raise ValueError("owner_id configurado obligatorio")
        self._owner_id = owner_id
        self._audit = audit_store
        self._clock = clock
        # REQ-G-022 acción (2): gancho para IMPL-5 (AC-024-8); no cuenta como cobertura.
        self._cancel_pending_entries = cancel_pending_entries or (lambda: None)
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(db_path))
        self._db.executescript(_DDL)
        row = self._db.execute("SELECT state_json FROM risk_state WHERE id=1").fetchone()
        initialized = row is None
        if row:
            s = json.loads(row[0])
        else:
            s = {"causes": [], "month": _month(clock()), "baselines_mxn": {}, "trade_counts": {},
                 "loss_streak": 0, "loss_streak_steps": [], "initial_stops": {}, "paper_started": False,
                 "notifications": [], "desync_release": {}}
        s.setdefault("desync_release", {})
        for n in s["notifications"]:              # avisos previos al acuse por id (FEAT-027)
            n.setdefault("id", uuid.uuid4().hex)
        self._s = json.loads(json.dumps(s))
        s["safe_mode"] = True          # REQ-G-038: siempre arranca en modo seguro
        # Evento de arranque: una fila perdida (STATE_INITIALIZED) se distingue de un reinicio (SAFE_MODE).
        stage = "STATE_INITIALIZED" if initialized else "SAFE_MODE"
        self._commit(s, [("LOCK_ACTIVATED", {"stage": stage, "db_path": str(db_path)},
                          "arranque en modo seguro (REQ-G-038, P26)", {"cause": "SAFE_MODE", "stage": stage},
                          "estado inicializado desde base vacía" if initialized else "reinicio: modo seguro",
                          None)])
        self._roll_month()

    def wire_cancel_pending_entries(self, fn: Callable[[], None]) -> None:
        """REQ-G-022 (2): el Execution Engine aporta la cancelación efectiva (FEAT-032)."""
        if not callable(fn):
            raise RiskStateError("cancelación de entradas pendientes no invocable")
        self._cancel_pending_entries = fn

    def close(self) -> None:
        self._db.close()

    # ------------------------------------------------------------ persistencia / auditoría
    def _persist(self) -> None:
        body = json.dumps(self._s, sort_keys=True)
        with self._db:
            self._db.execute("INSERT INTO risk_state(id, state_json) VALUES (1, ?) "
                             "ON CONFLICT(id) DO UPDATE SET state_json=excluded.state_json", (body,))

    def _commit(self, new_state: dict, events: list[tuple]) -> None:
        """Escribe el estado antes de auditar (REQ-G-032 (1)); si la escritura falla no
        cambia nada en memoria."""
        before = self._states()
        old, self._s = self._s, new_state
        try:
            self._persist()
        except Exception:
            self._s = old
            raise
        after = self._states()
        ts = _iso(self._clock())
        prev = None
        for (etype, inputs, formula, result, reason, operation_id) in events:
            ev = make_event(event_type=etype, correlation_id=f"risk-state-{self._s['month']}",
                            causation_id=prev, timestamp_utc=ts, inputs=inputs, formula=formula,
                            result=result, state_before=before, state_after=after, account_source=None,
                            operation_id=operation_id, reason=reason,
                            decision="BLOCKED" if etype == "LOCK_ACTIVATED" else None)
            self._audit.append(ev)
            prev = ev["audit_event_id"]

    def _copy(self) -> dict:
        return json.loads(json.dumps(self._s))

    def _activate(self, s: dict, cause: str, reason: str, events: list, inputs: dict | None = None) -> None:
        if cause not in CAUSES:
            raise ValueError(f"causa desconocida: {cause!r}")
        if cause in s["causes"]:
            return
        s["causes"] = sorted(s["causes"] + [cause])
        events.append(("LOCK_ACTIVATED", inputs or {}, f"activar {cause}", {"cause": cause}, reason, None))

    def _release(self, s: dict, cause: str, reason: str, events: list, inputs: dict | None = None) -> None:
        if cause not in s["causes"]:
            raise RiskStateError(f"{cause} no está activo")
        s["causes"] = [c for c in s["causes"] if c != cause]   # solo esa causa (AC-024-1)
        events.append(("LOCK_RELEASED", inputs or {}, f"liberar {cause}", {"cause": cause}, reason, None))

    def _roll_month(self) -> None:
        m = _month(self._clock())
        if m == self._s["month"]:
            return
        s, ev = self._copy(), []
        s["month"] = m
        if "MONTHLY_TRADE_LIMIT_LOCK" in s["causes"]:      # DEC-010 Q28: liberación automática
            self._release(s, "MONTHLY_TRADE_LIMIT_LOCK", "cambio de mes calendario (DEC-010 Q28)", ev,
                          {"new_month": m})
            s["notifications"].append({"id": uuid.uuid4().hex, "type": "MONTHLY_TRADE_LIMIT_RELEASED", "month": m})  # aviso Telegram: FEAT-027
        self._commit(s, ev)

    # ------------------------------------------------------------ consultas
    def _states(self) -> list[str]:
        return sorted(self._s["causes"]) or ["ACTIVE"]

    def states(self) -> list[str]:
        self._roll_month()
        return self._states()

    @property
    def safe_mode(self) -> bool:
        return self._s["safe_mode"]

    def entries_allowed(self) -> bool:
        self._roll_month()
        return not self._s["causes"] and not self._s["safe_mode"]

    def protective_actions_allowed(self) -> bool:
        """REQ-G-023/024: las acciones de protección y cierre siguen disponibles en todo estado."""
        return True

    def pre_phase3_block(self) -> str | None:
        """Detalle PRE_PHASE3_BLOCK (REQ-G-096 (3)) o None si puede haber entrada."""
        self._roll_month()
        for c in _BLOCK_ORDER:
            if c in self._s["causes"]:
                return "OPEN_POSITION" if c == "POSITION_OPEN" else c
        return "SAFE_MODE" if self._s["safe_mode"] else None

    @property
    def owner_id(self) -> str:
        return self._owner_id

    def loss_streak_next_step(self) -> str | None:
        """Siguiente paso de liberación de LOSS_STREAK_LOCK, o None si no está activo."""
        if "LOSS_STREAK_LOCK" not in self._s["causes"]:
            return None
        return LOSS_STREAK_STEPS[len(self._s["loss_streak_steps"])]

    def pending_notifications(self) -> list[dict]:
        return list(self._s["notifications"])

    def ack_notifications(self, ids: list[str]) -> None:
        """Retira de la cola, por `id`, las notificaciones entregadas por Telegram (FEAT-027): un
        aviso añadido entre el envío y el acuse no se pierde. Un id ya retirado se ignora
        (re-entrega tolerada). Si el envío falla no se llama."""
        if not isinstance(ids, list) or not all(isinstance(i, str) and i for i in ids):
            raise RiskStateError(f"acuse de notificaciones no válido: {ids!r}")
        s = self._copy()
        keep = [n for n in s["notifications"] if n.get("id") not in set(ids)]
        if len(keep) != len(s["notifications"]):
            s["notifications"] = keep
            self._commit(s, [])

    def _require_owner(self, owner_id, action: str) -> None:
        if not isinstance(owner_id, str) or not owner_id.strip():
            raise RiskStateError(f"{action} sin propietario")
        if owner_id != self._owner_id:
            raise RiskOwnerMismatch(f"{action}: remitente distinto del propietario configurado")

    # LockSet (verificación 11): bloqueos que impiden entradas, sin POSITION_OPEN (verificación 7)
    def active_locks(self) -> list[str]:
        self._roll_month()
        locks = [c for c in _BLOCK_ORDER if c != "POSITION_OPEN" and c in self._s["causes"]]
        return locks + (["SAFE_MODE"] if self._s["safe_mode"] else [])

    # MonthlyState (verificaciones 8 y 9)
    def monthly_baseline_mxn(self) -> Decimal:
        self._roll_month()
        b = self._s["baselines_mxn"].get(self._s["month"])
        if b is None:
            raise StateUnverifiable(f"MonthlyBaseline de {self._s['month']} no congelado")
        return Decimal(b)

    def monthly_trade_count(self) -> int:
        self._roll_month()
        return int(self._s["trade_counts"].get(self._s["month"], 0))

    # ------------------------------------------------------------ eventos de entrada
    def start_paper(self, fx_usdt_mxn: Decimal) -> Decimal:
        """Primer periodo de Paper: baseline 3,000 MXN, convertido a USDT con el FX vigente."""
        self._roll_month()
        if self._s["paper_started"]:
            raise RiskStateError("Paper ya iniciado; el capital inicial no se redefine")
        if self._s["month"] in self._s["baselines_mxn"]:
            raise RiskStateError("MonthlyBaseline del mes ya congelado; no se sobrescribe")
        if not isinstance(fx_usdt_mxn, Decimal) or not fx_usdt_mxn.is_finite() or fx_usdt_mxn <= 0:
            raise RiskStateError("tipo de cambio no verificable")
        usdt = PAPER_INITIAL_CAPITAL_MXN / fx_usdt_mxn
        s = self._copy()
        s["paper_started"] = True
        s["baselines_mxn"][s["month"]] = str(PAPER_INITIAL_CAPITAL_MXN)
        s["paper_initial_usdt"] = str(usdt)
        self._commit(s, [("EQUITY_UPDATE", {"initial_capital_mxn": PAPER_INITIAL_CAPITAL_MXN,
                                            "fx_usdt_mxn": fx_usdt_mxn},
                          "Capital_USDT = 3000 MXN / FX_USDT/MXN; MonthlyBaseline = 3000 MXN (DEC-038 Q49)",
                          {"initial_capital_usdt": usdt, "monthly_baseline_mxn": PAPER_INITIAL_CAPITAL_MXN},
                          "inicio de Paper", None)])
        return usdt

    def on_equity_update(self, equity_mxn: Decimal) -> Decimal:
        """Congela la referencia del mes con el primer equity del mes (si no existe) y evalúa
        el drawdown; ≥ 5 % activa MONTHLY_DRAWDOWN_LOCK (REQ-G-020..022)."""
        self._roll_month()
        if not isinstance(equity_mxn, Decimal) or not equity_mxn.is_finite():
            raise RiskStateError("equity no verificable")
        s, ev = self._copy(), []
        m = s["month"]
        if m not in s["baselines_mxn"]:
            s["baselines_mxn"][m] = str(equity_mxn)
            ev.append(("EQUITY_UPDATE", {"equity_mxn": equity_mxn}, "MonthlyBaseline = Equity_inicio_de_mes",
                       {"monthly_baseline_mxn": equity_mxn, "month": m}, "referencia mensual congelada", None))
        base = Decimal(s["baselines_mxn"][m])
        dd = (base - equity_mxn) / base * 100
        ev.append(("DRAWDOWN_UPDATE", {"monthly_baseline_mxn": base, "current_equity_mxn": equity_mxn},
                   "MonthlyDrawdown = (MonthlyBaseline − CurrentEquity) / MonthlyBaseline × 100",
                   {"monthly_drawdown_pct": dd}, "", None))
        triggered = dd >= DRAWDOWN_LIMIT_PCT and "MONTHLY_DRAWDOWN_LOCK" not in s["causes"]
        if dd >= DRAWDOWN_LIMIT_PCT:
            self._activate(s, "MONTHLY_DRAWDOWN_LOCK", "MonthlyDrawdown ≥ 5 % (INV-002)", ev,
                           {"monthly_drawdown_pct": dd})
        self._commit(s, ev)
        if triggered:
            self._cancel_pending_entries()   # REQ-G-022 (2): gancho IMPL-5
        return dd

    def on_position_opened(self, operation_id: str, initial_stop: Decimal) -> None:
        if "POSITION_OPEN" in self._s["causes"]:        # INV-003: segunda posición = transición no permitida
            s, ev = self._copy(), []
            self._activate(s, "MANUAL_REVIEW", "apertura con POSITION_OPEN activo (INV-003)", ev,
                           {"operation_id": operation_id, "open_operations": sorted(self._s["initial_stops"])})
            self._commit(s, ev)
            raise RiskStateError("ya existe una posición abierta (INV-003); MANUAL_REVIEW activado")
        s, ev = self._copy(), []
        self._activate(s, "POSITION_OPEN", "posición abierta (INV-003)", ev, {"operation_id": operation_id})
        s["initial_stops"][operation_id] = str(initial_stop)
        self._commit(s, ev)

    def on_position_closed(self, operation_id: str, net_pnl_usdt: Decimal) -> None:
        """Operación completada: cuenta para el límite mensual y para la racha (REQ-G-023)."""
        self._roll_month()
        if not isinstance(net_pnl_usdt, Decimal) or not net_pnl_usdt.is_finite():
            raise RiskStateError("PnL neto no verificable")
        if operation_id not in self._s["initial_stops"]:
            raise RiskStateError(f"cierre de operación desconocida: {operation_id!r}")
        s, ev = self._copy(), []
        if "POSITION_OPEN" in s["causes"]:
            self._release(s, "POSITION_OPEN", "posición cerrada", ev, {"operation_id": operation_id})
        s["initial_stops"].pop(operation_id, None)
        m = s["month"]
        s["trade_counts"][m] = int(s["trade_counts"].get(m, 0)) + 1
        if net_pnl_usdt < 0:
            s["loss_streak"] += 1
        elif net_pnl_usdt > 0:
            s["loss_streak"] = 0        # cero: ni incrementa ni reinicia
        if s["trade_counts"][m] >= MONTHLY_TRADE_LIMIT:
            self._activate(s, "MONTHLY_TRADE_LIMIT_LOCK", "8 operaciones completadas en el mes (INV-010)", ev,
                           {"monthly_trade_count": s["trade_counts"][m]})
        if s["loss_streak"] >= LOSS_STREAK_LIMIT and "LOSS_STREAK_LOCK" not in s["causes"]:
            s["loss_streak_steps"] = []
            self._activate(s, "LOSS_STREAK_LOCK", "3 pérdidas consecutivas (INV-011)", ev,
                           {"loss_streak": s["loss_streak"]})
        self._commit(s, ev)

    def activate_data_unavailable(self, reason: str) -> None:
        self._activate_condition("DATA_UNAVAILABLE", reason)

    def activate_exchange_desync(self, reason: str) -> None:
        self._activate_condition("EXCHANGE_DESYNC", reason)

    def _activate_condition(self, cause: str, reason: str) -> None:
        if not isinstance(reason, str) or not reason.strip():
            raise RiskStateError("activación sin motivo")
        s, ev = self._copy(), []
        self._activate(s, cause, reason, ev)
        if cause == "EXCHANGE_DESYNC":
            s["desync_release"] = {}     # una nueva discrepancia invalida evidencias previas
        self._commit(s, ev)

    def release_data_unavailable(self, evidence: dict) -> None:
        """Liberación automática tras re-verificar los datos (decisión del propietario, opción B)."""
        ev_ok = _check_evidence(evidence)
        s, ev = self._copy(), []
        self._release(s, "DATA_UNAVAILABLE", "datos re-verificados", ev, {"evidence": ev_ok})
        self._commit(s, ev)

    def record_desync_reconciliation(self, evidence: dict) -> None:
        """EXCHANGE_DESYNC (opción B): reconciliación correcta + confirmación del propietario,
        en cualquier orden; se libera solo cuando constan ambas."""
        ev_ok = _check_evidence(evidence)
        self._desync_progress("reconciliation", ev_ok)

    def confirm_desync_release(self, owner_id: str) -> None:
        self._require_owner(owner_id, "confirmación de EXCHANGE_DESYNC")
        self._desync_progress("owner_id", owner_id)

    def _desync_progress(self, key: str, value) -> None:
        if "EXCHANGE_DESYNC" not in self._s["causes"]:
            raise RiskStateError("EXCHANGE_DESYNC no está activo")
        s, ev = self._copy(), []
        s["desync_release"][key] = value
        rel = s["desync_release"]
        if "reconciliation" in rel and "owner_id" in rel:
            self._release(s, "EXCHANGE_DESYNC", f"reconciliación correcta y confirmación ({rel['owner_id']})",
                          ev, {"evidence": rel["reconciliation"], "owner_id": rel["owner_id"]})
            s["desync_release"] = {}
        self._commit(s, ev)

    def on_unlisted_transition(self, operation_id: str, from_state: str, to_state: str) -> None:
        s, ev = self._copy(), []
        self._activate(s, "MANUAL_REVIEW", f"transición no listada {from_state}→{to_state} (REQ-G-037)", ev,
                       {"operation_id": operation_id, "from": from_state, "to": to_state})
        self._commit(s, ev)

    def on_failure_with_preserved_state(self, operation_id: str, preserved_state: str, error: str) -> None:
        s, ev = self._copy(), []
        self._activate(s, "MANUAL_REVIEW", f"fallo con estado conservado {preserved_state} (REQ-G-037 regla 3)",
                       ev, {"operation_id": operation_id, "preserved_state": preserved_state, "error": error})
        self._commit(s, ev)

    def on_authorization_send_failure(self, operation_id: str) -> str:
        """DEC-038 Q57: AWAITING_AUTH ya persistido → INVALIDATED, sin bloqueo nuevo; aviso en el
        siguiente envío correcto. No activa MANUAL_REVIEW."""
        s = self._copy()
        s["notifications"].append({"id": uuid.uuid4().hex, "type": "AUTHORIZATION_SEND_FAILED",
                                   "operation_id": operation_id})
        self._commit(s, [])
        return "INVALIDATED"

    # ------------------------------------------------------------ liberaciones humanas
    def confirm_startup(self, owner_id: str) -> None:
        """Confirmación del propietario tras la reconciliación de arranque (REQ-G-038)."""
        self._require_owner(owner_id, "confirmación de salida del modo seguro")
        if not self._s["safe_mode"]:
            raise RiskStateError("el modo seguro no está activo")
        s = self._copy()
        s["safe_mode"] = False
        self._commit(s, [("LOCK_RELEASED", {"stage": "SAFE_MODE_EXIT", "owner_id": owner_id},
                          "salida de modo seguro por confirmación del propietario (REQ-G-038)",
                          {"cause": "SAFE_MODE", "stage": "SAFE_MODE_EXIT"}, f"confirmación ({owner_id})", None)])

    def release_monthly_drawdown_lock(self, owner_id: str) -> None:
        self._require_owner(owner_id, "liberación de MONTHLY_DRAWDOWN_LOCK")
        s, ev = self._copy(), []
        self._release(s, "MONTHLY_DRAWDOWN_LOCK", f"revisión y autorización humana ({owner_id})", ev)
        self._commit(s, ev)

    def release_manual_review(self, owner_id: str) -> None:
        self._require_owner(owner_id, "liberación de MANUAL_REVIEW")
        s, ev = self._copy(), []
        self._release(s, "MANUAL_REVIEW", f"revisión del propietario ({owner_id})", ev)
        self._commit(s, ev)

    def record_loss_streak_step(self, step: str, owner_id: str) -> None:
        """4 pasos en orden; el cuarto (autorización explícita) libera LOSS_STREAK_LOCK."""
        if "LOSS_STREAK_LOCK" not in self._s["causes"]:
            raise RiskStateError("LOSS_STREAK_LOCK no está activo")
        self._require_owner(owner_id, "paso de liberación de LOSS_STREAK_LOCK")
        done = self._s["loss_streak_steps"]
        if len(done) >= len(LOSS_STREAK_STEPS) or step != LOSS_STREAK_STEPS[len(done)]:
            raise RiskStateError(f"paso fuera de orden: {step}")
        s, ev = self._copy(), []
        s["loss_streak_steps"].append(step)
        ev.append(("LOCK_RELEASED", {"stage": "LOSS_STREAK_RELEASE_STEP", "step": step, "owner_id": owner_id,
                                     "step_number": len(s["loss_streak_steps"])},
                   "liberación de LOSS_STREAK_LOCK en 4 pasos (RISK_POLICY)",
                   {"cause": "LOSS_STREAK_LOCK", "stage": "LOSS_STREAK_RELEASE_STEP",
                    "released": len(s["loss_streak_steps"]) == len(LOSS_STREAK_STEPS)},
                   f"paso {step} ({owner_id})", None))
        if len(s["loss_streak_steps"]) == len(LOSS_STREAK_STEPS):
            self._release(s, "LOSS_STREAK_LOCK", f"4 pasos completados ({owner_id})", ev,
                          {"steps": s["loss_streak_steps"]})
            s["loss_streak_steps"] = []
        self._commit(s, ev)

    # ------------------------------------------------------------ stop (INV-009)
    def validate_stop_adjustment(self, operation_id: str, requested_stop: Decimal, *, apply: bool = True) -> bool:
        """STOP_ADJUSTMENT_REQUESTED: P_stop_nuevo ≥ P_stop_inicial (Long). Siempre auditado.
        Disponible en todo estado (acción de protección)."""
        init = self._s["initial_stops"].get(operation_id)
        ok = (init is not None and isinstance(requested_stop, Decimal) and requested_stop.is_finite()
              and requested_stop >= Decimal(init))
        s = self._copy()
        if ok and apply:      # apply=False: se registra como vigente solo con confirm_stop
            s.setdefault("current_stops", {})[operation_id] = str(requested_stop)
        self._commit(s, [("STOP_LOSS_MODIFICATION",
                          {"operation_id": operation_id, "initial_stop": init, "requested_stop": requested_stop},
                          "P_stop_nuevo ≥ P_stop_inicial (INV-009)", {"accepted": ok},
                          "aceptada" if ok else "rechazada: amplía el riesgo inicial o stop no verificable",
                          operation_id)])
        return ok

    def confirm_stop(self, operation_id: str, stop: Decimal, *, applied: bool = True) -> None:
        """Resultado de la colocación de un stop: solo `applied` lo deja como vigente. No valida:
        úsese solo tras `validate_stop_adjustment(apply=False)`. Única excepción, deliberada: la
        protección adopta un stop propio abierto MÁS ALTO que el registrado (nunca lo baja)."""
        s = self._copy()
        if applied:
            s.setdefault("current_stops", {})[operation_id] = str(stop)
        self._commit(s, [("STOP_LOSS_MODIFICATION", {"operation_id": operation_id, "requested_stop": stop},
                          "stop vigente solo tras verificar su colocación", {"applied": applied},
                          "aplicada" if applied else "no aplicada: la colocación no se verificó",
                          operation_id)])
