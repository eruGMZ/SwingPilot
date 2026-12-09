"""Almacén durable de operaciones (REQ-G-032 (1), REQ-G-037; FEAT-026).

SQLite (`state.db`, tabla `operations`, referencia CR-005 §E): una fila por operación con su
estado actual; `operation_transitions` es el historial append-only de transiciones (incluidas
las rechazadas). Implementa la interfaz `OperationStore` del Risk Manager (verificaciones 7/13).
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

PRE_EXECUTION = ("PROPOSED", "RISK_APPROVED", "AWAITING_AUTH", "AUTHORIZED")
TERMINAL = ("RISK_REJECTED", "AUTH_REJECTED", "AUTH_EXPIRED", "ENTRY_FAILED", "CLOSED", "INVALIDATED")
# REQ-G-037 regla 4: a lo sumo una operación en estos estados (INV-003).
SINGLE_ACTIVE = ("AUTHORIZED", "ENTRY_PENDING", "ENTRY_FILLED", "POSITION_OPEN", "EXIT_PENDING")
POSITION_STATES = ("ENTRY_FILLED", "POSITION_OPEN", "EXIT_PENDING")
ALLOWED = {
    "PROPOSED": ("RISK_APPROVED", "RISK_REJECTED"),
    "RISK_APPROVED": ("AWAITING_AUTH", "INVALIDATED"),
    "AWAITING_AUTH": ("AUTHORIZED", "AUTH_REJECTED", "AUTH_EXPIRED", "INVALIDATED"),
    "AUTHORIZED": ("ENTRY_PENDING", "INVALIDATED"),
    "ENTRY_PENDING": ("ENTRY_FILLED", "ENTRY_FAILED", "INVALIDATED"),
    "ENTRY_FILLED": ("POSITION_OPEN", "EXIT_PENDING"),
    "POSITION_OPEN": ("EXIT_PENDING",),
    "EXIT_PENDING": ("CLOSED", "POSITION_OPEN"),
}

_DDL = """
CREATE TABLE IF NOT EXISTS operations (
    operation_id   TEXT PRIMARY KEY,
    proposal_id    TEXT NOT NULL,
    correlation_id TEXT NOT NULL,
    state          TEXT NOT NULL,
    record_json    TEXT NOT NULL,
    last_error     TEXT,
    updated_utc    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS operation_transitions (
    seq          INTEGER PRIMARY KEY AUTOINCREMENT,
    operation_id TEXT NOT NULL,
    from_state   TEXT,
    to_state     TEXT NOT NULL,
    accepted     INTEGER NOT NULL,
    reason       TEXT NOT NULL,
    ts_utc       TEXT NOT NULL
);
-- REQ-G-037 regla 4 (INV-003) impuesta por la base: a lo sumo una fila en estados de operación activa.
CREATE UNIQUE INDEX IF NOT EXISTS operations_single_active ON operations((1))
    WHERE state IN ('AUTHORIZED','ENTRY_PENDING','ENTRY_FILLED','POSITION_OPEN','EXIT_PENDING');
CREATE TRIGGER IF NOT EXISTS op_transitions_no_update BEFORE UPDATE ON operation_transitions
BEGIN SELECT RAISE(ABORT, 'operation_transitions es inmutable'); END;
CREATE TRIGGER IF NOT EXISTS op_transitions_no_delete BEFORE DELETE ON operation_transitions
BEGIN SELECT RAISE(ABORT, 'operation_transitions es inmutable'); END;
CREATE TABLE IF NOT EXISTS order_intents (
    client_order_id TEXT PRIMARY KEY,
    operation_id    TEXT NOT NULL,
    correlation_id  TEXT NOT NULL,
    seq             INTEGER NOT NULL,
    side            TEXT NOT NULL,
    order_type      TEXT NOT NULL,
    quantity        TEXT NOT NULL,
    created_utc     TEXT NOT NULL,
    UNIQUE (correlation_id, seq)
);
-- FEAT-033: nivel y pareja OCO de cada intención de salida, escritos junto con su order_intents.
CREATE TABLE IF NOT EXISTS exit_intent_details (
    client_order_id TEXT PRIMARY KEY, level_price TEXT, pair_id TEXT
);
CREATE TABLE IF NOT EXISTS cancel_intents (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, operation_id TEXT NOT NULL,
    client_order_id TEXT NOT NULL, created_utc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS protection (
    operation_id TEXT PRIMARY KEY, entry_quantity TEXT NOT NULL, stop_price TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reported_fills (fill_id INTEGER PRIMARY KEY);
"""


def client_order_id(correlation_id: str, seq: int) -> str:
    """Identificador de cliente determinista (REQ-G-032 (3); IMPL-5_plan §1 principio 7)."""
    return f"sp-{hashlib.sha256(correlation_id.encode()).hexdigest()[:24]}-{seq}"


def _identity(p: dict) -> tuple:
    return (p.get("asset"), p.get("direction"), str(p.get("entry_price_target")), str(p.get("stop_loss_price")),
            p.get("strategy_id"), p.get("strategy_version"))


class OperationStore:
    def __init__(self, path: str | Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.path = Path(path)
        self._db = sqlite3.connect(str(path))
        self._db.executescript(_DDL)

    def close(self) -> None:
        self._db.close()

    # ---------------------------------------------------------------- escritura
    def create(self, operation_id: str, proposal: dict, ts: str) -> None:
        rec = {"proposal": proposal}
        with self._db:
            self._db.execute("INSERT INTO operations VALUES (?,?,?,?,?,?,?)",
                             (operation_id, proposal["proposal_id"], proposal["correlation_id"], "PROPOSED",
                              json.dumps(rec, sort_keys=True), None, ts))
            self._log(operation_id, None, "PROPOSED", True, "TRADE_PROPOSAL recibido", ts)

    def write_transition(self, operation_id: str, from_state: str, to_state: str, record: dict,
                         reason: str, ts: str) -> None:
        """Escritura atómica condicionada al estado leído (sin carreras). Nunca escribe ENTRY_PENDING:
        su único escritor es `consume_verdict` (puerta de ejecución; DEC-038 Q53)."""
        if to_state == "ENTRY_PENDING":
            raise PermissionError(f"{operation_id}: ENTRY_PENDING solo se alcanza consumiendo un veredicto de la puerta")
        with self._db:
            self._db.execute("BEGIN IMMEDIATE")
            self._check_verdict_unchanged(operation_id, record)
            cur = self._db.execute(
                "UPDATE operations SET state=?, record_json=?, updated_utc=? WHERE operation_id=? AND state=?",
                (to_state, json.dumps(record, sort_keys=True), ts, operation_id, from_state))
            if cur.rowcount != 1:
                raise sqlite3.IntegrityError(f"{operation_id}: estado cambió o no existe (esperado {from_state})")
            self._log(operation_id, from_state, to_state, True, reason, ts)

    def update_record(self, operation_id: str, state: str, record: dict, reason: str, ts: str) -> None:
        """Actualiza el registro sin cambiar de estado (p. ej. authorization_reference); se registra
        como actualización, no como transición. Rechaza cualquier cambio de `verdict`: su único
        escritor es `_gate_write_verdict` (puerta)."""
        with self._db:
            self._db.execute("BEGIN IMMEDIATE")
            self._check_verdict_unchanged(operation_id, record)
            self._write_record(operation_id, state, record, f"RECORD_UPDATE: {reason}", ts)

    def _gate_write_verdict(self, operation_id: str, record: dict, ts: str) -> None:
        """Único escritor de `verdict` (solo lo llama execution_gate). Exige estado AUTHORIZED."""
        with self._db:
            self._db.execute("BEGIN IMMEDIATE")
            self._write_record(operation_id, "AUTHORIZED", record, "RECORD_UPDATE: veredicto de la puerta emitido", ts)

    def _write_record(self, operation_id, state, record, reason, ts):
        cur = self._db.execute(
            "UPDATE operations SET record_json=?, updated_utc=? WHERE operation_id=? AND state=?",
            (json.dumps(record, sort_keys=True), ts, operation_id, state))
        if cur.rowcount != 1:
            raise sqlite3.IntegrityError(f"{operation_id}: estado cambió o no existe (esperado {state})")
        self._log(operation_id, state, state, True, reason, ts)

    def _check_verdict_unchanged(self, operation_id: str, record: dict) -> None:
        row = self._db.execute("SELECT json_extract(record_json,'$.verdict') FROM operations WHERE operation_id=?",
                               (operation_id,)).fetchone()
        stored = json.loads(row[0]) if row and row[0] is not None else None
        if record.get("verdict") != stored:
            raise PermissionError(f"{operation_id}: `verdict` solo lo escribe la puerta de ejecución")

    def consume_verdict(self, operation_id: str, verdict_id: str, digest: str, to_state: str, ts: str,
                        quantity: str | None = None, now_utc: str | None = None) -> bool:
        """Consumo atómico de un solo uso: una única sentencia UPDATE (json_set, sin
        lectura-modificación-escritura) condicionada a AUTHORIZED, verdict_id, digest y no consumido;
        el consumo siempre sale de AUTHORIZED. La intención de la orden de entrada se escribe en la
        misma transacción (AC-032-1): sin intención no hay consumo (`quantity` es NOT NULL). Con
        `now_utc` (formato ISO con Z del reloj del servicio) la vigencia es parte de la misma sentencia."""
        if to_state != "ENTRY_PENDING":
            return False
        with self._db:
            cur = self._db.execute(
                "UPDATE operations SET record_json=json_set(record_json,'$.verdict.consumed',json('true')), "
                "state=?, updated_utc=? WHERE operation_id=? AND state='AUTHORIZED' "
                "AND json_extract(record_json,'$.verdict.verdict_id')=? "
                "AND json_extract(record_json,'$.verdict.digest')=? "
                "AND json_extract(record_json,'$.verdict.consumed')=0 "
                "AND (? IS NULL OR json_extract(record_json,'$.human_authorization.valid_until_utc')>=?)",
                (to_state, ts, operation_id, verdict_id, digest, now_utc, now_utc))
            if cur.rowcount != 1:
                return False
            self._log(operation_id, "AUTHORIZED", to_state, True, f"VERDICT_CONSUMED {verdict_id}", ts)
            cid = self._db.execute("SELECT correlation_id FROM operations WHERE operation_id=?",
                                   (operation_id,)).fetchone()[0]
            seq = self._db.execute("SELECT COALESCE(MAX(seq),0)+1 FROM order_intents WHERE correlation_id=?",
                                   (cid,)).fetchone()[0]
            self._db.execute("INSERT INTO order_intents VALUES (?,?,?,?,?,?,?,?)",
                             (client_order_id(cid, seq), operation_id, cid, seq, "BUY", "MARKET", quantity, ts))
            return True

    def record_rejected_transition(self, operation_id: str, from_state: str | None, to_state: str,
                                   reason: str, ts: str) -> None:
        with self._db:
            self._log(operation_id, from_state, to_state, False, reason, ts)
            self._db.execute("UPDATE operations SET last_error=? WHERE operation_id=?", (reason, operation_id))

    def _log(self, op, frm, to, ok, reason, ts):
        self._db.execute("INSERT INTO operation_transitions(operation_id,from_state,to_state,accepted,reason,ts_utc) "
                         "VALUES (?,?,?,?,?,?)", (op, frm, to, int(ok), reason, ts))

    # ---------------------------------------------------------------- lectura
    def get(self, operation_id: str) -> dict | None:
        row = self._db.execute("SELECT state, record_json, last_error FROM operations WHERE operation_id=?",
                               (operation_id,)).fetchone()
        if row is None:
            return None
        return {"operation_id": operation_id, "state": row[0], "record": json.loads(row[1]), "last_error": row[2]}

    def order_intents(self, operation_id: str) -> list[dict]:
        """Intenciones de ENTRADA de una operación (recuperación, FEAT-035); las de salida, en
        `exit_intents`."""
        cur = self._db.execute("SELECT client_order_id, seq, side, order_type, quantity, created_utc "
                               "FROM order_intents WHERE operation_id=? AND side='BUY' ORDER BY seq", (operation_id,))
        names = [c[0] for c in cur.description]
        return [dict(zip(names, row)) for row in cur.fetchall()]

    # ---------------------------------------------------------------- protección (FEAT-033)
    def add_exit_intents(self, operation_id: str, orders: list[tuple], ts: str) -> list[str]:
        """`orders`: (order_type, cantidad, nivel | None). Dos órdenes forman una OCO. Atómico."""
        with self._db:
            self._db.execute("BEGIN IMMEDIATE")
            cid = self._db.execute("SELECT correlation_id FROM operations WHERE operation_id=?",
                                   (operation_id,)).fetchone()[0]
            first = self._db.execute("SELECT COALESCE(MAX(seq),0)+1 FROM order_intents WHERE correlation_id=?",
                                     (cid,)).fetchone()[0]
            ids = [client_order_id(cid, first + i) for i in range(len(orders))]
            for i, (order_type, quantity, level) in enumerate(orders):
                self._db.execute("INSERT INTO order_intents VALUES (?,?,?,?,?,?,?,?)",
                                 (ids[i], operation_id, cid, first + i, "SELL", order_type, str(quantity), ts))
                self._db.execute("INSERT INTO exit_intent_details VALUES (?,?,?)",
                                 (ids[i], None if level is None else str(level),
                                  ids[1 - i] if len(ids) == 2 else None))
        return ids

    def exit_intents(self, operation_id: str) -> list[dict]:
        cur = self._db.execute(
            "SELECT i.client_order_id, i.seq, i.side, i.order_type, i.quantity, d.level_price, d.pair_id "
            "FROM order_intents i JOIN exit_intent_details d USING (client_order_id) "
            "WHERE i.operation_id=? ORDER BY i.seq", (operation_id,))
        names = [c[0] for c in cur.description]
        return [dict(zip(names, row)) for row in cur.fetchall()]

    def add_cancel_intent(self, operation_id: str, client_order_id_: str, ts: str) -> None:
        with self._db:
            self._db.execute("INSERT INTO cancel_intents(operation_id,client_order_id,created_utc) VALUES (?,?,?)",
                             (operation_id, client_order_id_, ts))

    def protection(self, operation_id: str) -> tuple[str, str] | None:
        """(cantidad de la entrada, stop vigente)."""
        return self._db.execute("SELECT entry_quantity, stop_price FROM protection WHERE operation_id=?",
                                (operation_id,)).fetchone()

    def set_protection(self, operation_id: str, entry_quantity: str, stop_price: str) -> None:
        with self._db:
            self._db.execute("INSERT OR REPLACE INTO protection VALUES (?,?,?)",
                             (operation_id, entry_quantity, stop_price))

    def last_transition_reason(self, operation_id: str, to_state: str) -> str | None:
        row = self._db.execute("SELECT reason FROM operation_transitions WHERE operation_id=? AND to_state=? "
                               "AND accepted=1 ORDER BY seq DESC LIMIT 1", (operation_id, to_state)).fetchone()
        return None if row is None else row[0]

    def fill_reported(self, fill_id: int) -> bool:
        return self._db.execute("SELECT 1 FROM reported_fills WHERE fill_id=?", (fill_id,)).fetchone() is not None

    def mark_fill_reported(self, fill_id: int) -> None:
        with self._db:
            self._db.execute("INSERT OR IGNORE INTO reported_fills VALUES (?)", (fill_id,))

    def in_states(self, states) -> list[str]:
        q = ",".join("?" * len(states))
        return [r[0] for r in self._db.execute(
            f"SELECT operation_id FROM operations WHERE state IN ({q}) ORDER BY operation_id", tuple(states))]

    def transitions(self, operation_id: str) -> list[tuple]:
        return self._db.execute("SELECT from_state,to_state,accepted,reason FROM operation_transitions "
                                "WHERE operation_id=? ORDER BY seq", (operation_id,)).fetchall()

    # ---------------------------------------------------------------- interfaz del Risk Manager
    def has_open_position_or_pending_entry(self) -> bool:
        """Verificación 7 (INV-003): operación autorizada, con entrada pendiente o posición."""
        return bool(self.in_states(SINGLE_ACTIVE))

    def has_active_identical_proposal(self, proposal: dict, *, exclude_operation_id: str | None = None) -> bool:
        """Verificación 13: otra operación no terminal con el mismo proposal_id o el mismo contenido."""
        key = _identity(proposal)
        rows = self._db.execute(
            "SELECT operation_id, proposal_id, record_json FROM operations WHERE state NOT IN "
            f"({','.join('?' * len(TERMINAL))})", TERMINAL).fetchall()
        return any(op != exclude_operation_id and
                   (pid == proposal.get("proposal_id") or _identity(json.loads(rec)["proposal"]) == key)
                   for op, pid, rec in rows)


class EvaluationView:
    """Vista del almacén para una evaluación: la verificación 13 no cuenta la propia operación."""

    def __init__(self, store: OperationStore, operation_id: str):
        self._store, self._op = store, operation_id

    def has_open_position_or_pending_entry(self) -> bool:
        return self._store.has_open_position_or_pending_entry()

    def has_active_identical_proposal(self, proposal: dict) -> bool:
        return self._store.has_active_identical_proposal(proposal, exclude_operation_id=self._op)
