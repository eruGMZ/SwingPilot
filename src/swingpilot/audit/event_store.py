"""Almacén de eventos inmutable y reconstrucción por correlation_id
(REQ-G-062, REQ-G-076, REQ-G-141; TC-MSG-003, TC-SEC-004, TC-AC-04).

Decisión de implementación: SQLite (tecnología ya fijada para trades.db,
architecture.md §5), tabla `audit_events` append-only. Los triggers prohíben
UPDATE y DELETE. NO resuelve el pendiente «almacenamiento durable del estado»
de FASE 2: esto es el registro de auditoría de mensajes, no el estado operativo.
"""
import json
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from swingpilot.contracts import validate_message

_DDL = """
CREATE TABLE IF NOT EXISTS audit_events (
    seq            INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id     TEXT NOT NULL UNIQUE,
    correlation_id TEXT NOT NULL,
    causation_id   TEXT,
    message_type   TEXT NOT NULL,
    timestamp_utc  TEXT NOT NULL,
    message_json   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_correlation ON audit_events(correlation_id);
CREATE TRIGGER IF NOT EXISTS audit_events_no_update
BEFORE UPDATE ON audit_events
BEGIN SELECT RAISE(ABORT, 'audit_events es inmutable: UPDATE prohibido'); END;
CREATE TRIGGER IF NOT EXISTS audit_events_no_delete
BEFORE DELETE ON audit_events
BEGIN SELECT RAISE(ABORT, 'audit_events es inmutable: DELETE prohibido'); END;
"""


class EventStoreError(RuntimeError):
    pass


class SecretLeakError(EventStoreError):
    """El mensaje contiene una credencial: no se guarda (el registro es inmutable)."""


@dataclass
class ChainReport:
    correlation_id: str
    messages: list[dict]
    roots: list[str] = field(default_factory=list)
    orphans: list[str] = field(default_factory=list)  # causation_id inexistente en la cadena

    @property
    def complete(self) -> bool:
        """Cadena con al menos un mensaje, sin huérfanos y con un único origen."""
        return bool(self.messages) and not self.orphans and len(self.roots) == 1


def _canonical(msg: dict) -> str:
    return json.dumps(msg, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


class EventStore:
    def __init__(self, path: str | Path, *, secret_check: Callable[[str], bool] | None = None):
        """`secret_check` (p. ej. CredentialVault.contains_secret): si devuelve True para
        el mensaje serializado, se rechaza antes de escribir (REQ-G-033, TC-SEC-006)."""
        self._secret_check = secret_check
        self._db = sqlite3.connect(str(path))
        self._db.executescript(_DDL)

    def close(self) -> None:
        self._db.close()

    def append(self, message: dict) -> bool:
        """Valida y agrega. Idempotente: reenviar el mismo mensaje idéntico devuelve
        False sin duplicar; un message_id repetido con contenido distinto es error
        (los registros históricos no se sobrescriben). Mensaje inválido: se lanza
        la excepción de validación y no se guarda nada."""
        validate_message(message)
        body = _canonical(message)
        if self._secret_check is not None and self._secret_check(body):
            raise SecretLeakError(f"mensaje {message['message_id']} contiene una credencial; no se registra")
        row = self._db.execute(
            "SELECT message_json FROM audit_events WHERE message_id=?",
            (message["message_id"],)).fetchone()
        if row:
            if row[0] == body:
                return False
            raise EventStoreError(f"message_id {message['message_id']} ya existe con contenido distinto")
        with self._db:
            self._db.execute(
                "INSERT INTO audit_events(message_id,correlation_id,causation_id,"
                "message_type,timestamp_utc,message_json) VALUES (?,?,?,?,?,?)",
                (message["message_id"], message["correlation_id"], message["causation_id"],
                 message["message_type"], message["timestamp_utc"], body))
        return True

    def get_chain(self, correlation_id: str) -> ChainReport:
        rows = self._db.execute(
            "SELECT message_json FROM audit_events WHERE correlation_id=? ORDER BY seq",
            (correlation_id,)).fetchall()
        msgs = [json.loads(r[0]) for r in rows]
        ids = {m["message_id"] for m in msgs}
        roots = [m["message_id"] for m in msgs if m["causation_id"] is None]
        orphans = [m["message_id"] for m in msgs
                   if m["causation_id"] is not None and m["causation_id"] not in ids]
        return ChainReport(correlation_id, msgs, roots, orphans)

    def count(self) -> int:
        return self._db.execute("SELECT COUNT(*) FROM audit_events").fetchone()[0]


# --- Auditoría del Risk Manager (api_contracts.md §6; FEAT-025, DEC-038) ---------------
# Los eventos de §6 (EQUITY_UPDATE, POSITION_SIZING, ...) no son mensajes del catálogo §2,
# por eso viven en una tabla propia con la misma garantía append-only (IMPL-4_plan §6).

RISK_AUDIT_EVENT_TYPES = (
    "EQUITY_UPDATE", "RISK_BUDGET_CALCULATION", "POSITION_SIZING", "TRADE_VALIDATION",
    "TRADE_REJECTION", "HUMAN_AUTHORIZATION", "ORDER_EXECUTION", "STOP_LOSS_MODIFICATION",
    "POSITION_CLOSE", "REALIZED_LOSS", "DRAWDOWN_UPDATE", "LOCK_ACTIVATED", "LOCK_RELEASED",
    "BINANCE_SYNC_ERROR",
)

RISK_AUDIT_REQUIRED = (
    "audit_event_id", "correlation_id", "causation_id", "event_type", "timestamp_utc",
    "component", "component_version", "inputs", "formula_applied", "result",
    "risk_manager_state_before", "risk_manager_state_after", "policy_version",
    "operation_id", "account_source", "equity", "risk_budget", "effective_risk",
    "position_size", "decision", "reason", "actor",
)

_RISK_DDL = """
CREATE TABLE IF NOT EXISTS risk_audit_events (
    seq            INTEGER PRIMARY KEY AUTOINCREMENT,
    audit_event_id TEXT NOT NULL UNIQUE,
    correlation_id TEXT NOT NULL,
    event_type     TEXT NOT NULL,
    timestamp_utc  TEXT NOT NULL,
    event_json     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_risk_audit_correlation ON risk_audit_events(correlation_id);
CREATE TRIGGER IF NOT EXISTS risk_audit_events_no_update
BEFORE UPDATE ON risk_audit_events
BEGIN SELECT RAISE(ABORT, 'risk_audit_events es inmutable: UPDATE prohibido'); END;
CREATE TRIGGER IF NOT EXISTS risk_audit_events_no_delete
BEFORE DELETE ON risk_audit_events
BEGIN SELECT RAISE(ABORT, 'risk_audit_events es inmutable: DELETE prohibido'); END;
"""


class RiskAuditStore:
    """Almacén append-only de eventos de auditoría del Risk Manager (§6)."""

    def __init__(self, path: str | Path):
        self._db = sqlite3.connect(str(path))
        self._db.executescript(_RISK_DDL)

    def close(self) -> None:
        self._db.close()

    def append(self, event: dict) -> None:
        missing = [k for k in RISK_AUDIT_REQUIRED if k not in event]
        if missing:
            raise EventStoreError(f"evento de auditoría incompleto: faltan {missing}")
        if event["event_type"] not in RISK_AUDIT_EVENT_TYPES:
            raise EventStoreError(f"event_type no permitido: {event['event_type']!r}")
        with self._db:
            self._db.execute(
                "INSERT INTO risk_audit_events(audit_event_id,correlation_id,event_type,"
                "timestamp_utc,event_json) VALUES (?,?,?,?,?)",
                (event["audit_event_id"], event["correlation_id"], event["event_type"],
                 event["timestamp_utc"], _canonical(event)))

    def by_correlation(self, correlation_id: str) -> list[dict]:
        rows = self._db.execute(
            "SELECT event_json FROM risk_audit_events WHERE correlation_id=? ORDER BY seq",
            (correlation_id,)).fetchall()
        return [json.loads(r[0]) for r in rows]

    def by_operation(self, operation_id: str) -> list[dict]:
        """Eventos de una operación (REQ-G-037): reconstrucción por evaluación, no solo por correlation_id."""
        rows = self._db.execute(
            "SELECT event_json FROM risk_audit_events WHERE json_extract(event_json, '$.operation_id')=? "
            "ORDER BY seq", (operation_id,)).fetchall()
        return [json.loads(r[0]) for r in rows]

    def count(self) -> int:
        return self._db.execute("SELECT COUNT(*) FROM risk_audit_events").fetchone()[0]
