"""Puerta de ejecución estructural (FEAT-026 AC-026-5..7; INV-008, REQ-G-039, 040, 042, P20; DEC-040).

`execution_gate` es la ÚNICA función que construye un `ExecutionVerdict`; la ruta de envío de
órdenes (IMPL-5) solo acepta un veredicto que `verify_verdict` valida y consume (un solo uso).

La puerta re-verifica en el momento de ejecutar:
- autorización vinculada a la aprobación y a la propuesta;
- hash del registro frente al hash del evento HUMAN_AUTHORIZATION append-only;
- identidad del propietario configurado;
- vigencia con la hora del backend;
- instrumento/dirección frente a la aprobación y a BTC/USDT + LONG (INV-004/005);
- cantidad ≤ máximo redondeado por stepSize;
- precio con desvío ≤ 0.5 % (P20) y cota de pérdida hasta el stop (INV-009, §5);
- condiciones de riesgo vigentes.

Rechazo material → INVALIDATED; integridad/identidad → INVALIDATED + MANUAL_REVIEW;
error transitorio → sin cambio de estado (Fail-Closed). Todo intento queda auditado.

Límite residual (documentado): dentro de un mismo proceso Python no puede impedir
`object.__new__`/`object.__setattr__` sobre `ExecutionVerdict`. Los controles efectivos son:
(1) el digest del veredicto almacenado y su consumo atómico de un solo uso en `verify_verdict`;
(2) un único escritor de `verdict` en el almacén (`OperationStore._gate_write_verdict`, solo
llamado aquí; `update_record`/`write_transition` rechazan cualquier cambio de `verdict`);
(3) la exploración estática de `src/` (tests/security/test_execution_gate.py).
"""
from __future__ import annotations

import hashlib
import json
import threading
import uuid
from dataclasses import dataclass, fields
from datetime import datetime, timezone
from decimal import ROUND_FLOOR, Decimal

from swingpilot.risk.audit import make_event

PRICE_TOLERANCE = Decimal("0.005")            # REQ-G-P20
COST_RESERVE = Decimal("0.003")               # 2 × comisión 0.10 % + slippage 0.10 % (informativo: se cancela)
HASH_FIELDS = ("risk_authorization_id", "proposal_id", "max_quantity", "entry_max", "stop_loss_min",
               "valid_until_utc")
_GATE_TOKEN = object()                        # marca de acuñación; solo execution_gate la activa
_mint = threading.local()


class GateRejected(Exception):
    def __init__(self, message: str, kind: str = "MATERIAL"):
        super().__init__(message)
        self.kind = kind                      # MATERIAL | INTEGRITY | STATE | TRANSIENT


class VerdictInvalid(Exception):
    pass


def canonical(v) -> str:
    return str(Decimal(str(v))) if isinstance(v, (int, float, Decimal)) and not isinstance(v, bool) else str(v)


def authorization_hash(values: dict) -> str:
    """SHA-256 del JSON canónico de los 6 campos de AC-026-5 (decimales vía Decimal(str(x)))."""
    body = {k: canonical(values[k]) for k in HASH_FIELDS}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True)
class OrderIntent:
    operation_id: str
    instrument: str
    direction: str
    quantity: Decimal
    price: Decimal


@dataclass(frozen=True)
class ExecutionVerdict:
    verdict_id: str
    operation_id: str
    human_authorization_id: str
    risk_authorization_id: str
    instrument: str
    direction: str
    quantity: Decimal
    price: Decimal
    stop_loss_min: Decimal
    verified_at_utc: str

    def __post_init__(self):
        if getattr(_mint, "token", None) is not _GATE_TOKEN:
            raise TypeError("ExecutionVerdict solo lo produce execution_gate")

    def __init_subclass__(cls, **kw):
        raise TypeError("ExecutionVerdict no admite subclases")

    def __reduce__(self):
        raise TypeError("ExecutionVerdict no es copiable ni serializable")

    def __reduce_ex__(self, protocol):
        raise TypeError("ExecutionVerdict no es copiable ni serializable")

    def __copy__(self):
        raise TypeError("ExecutionVerdict no es copiable")

    def __deepcopy__(self, memo):
        raise TypeError("ExecutionVerdict no es copiable")


def verdict_digest(v: ExecutionVerdict) -> str:
    body = {f.name: canonical(object.__getattribute__(v, f.name)) for f in fields(ExecutionVerdict)}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _iso(dt: datetime) -> str:
    if not isinstance(dt, datetime) or dt.tzinfo is None:
        raise GateRejected("reloj sin zona horaria", "TRANSIENT")
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def execution_gate(intent: OrderIntent, *, service, step_size: Decimal) -> ExecutionVerdict:
    """`service` (OperationService) aporta almacén, estados, auditoría, reloj y el propietario
    configurado: la identidad no la elige quien llama."""
    store, risk_states = service.store, service.risk_states
    now = service._clock()
    ts = _iso(now)
    checks: list[str] = []
    op = None
    try:
        if type(intent) is not OrderIntent:
            raise GateRejected("intención de orden no conforme", "STATE")
        op = store.get(intent.operation_id)
        if op is None:
            raise GateRejected("operación inexistente", "STATE")
        if op["state"] != "AUTHORIZED":
            raise GateRejected(f"operación en {op['state']}, no AUTHORIZED", "STATE")
        checks.append("state")
        rec = op["record"]
        if (rec.get("verdict") or {}).get("consumed") is True:
            raise GateRejected("autorización ya consumida por un veredicto", "STATE")
        ha, ra = rec.get("human_authorization"), rec.get("risk_approval")
        if not ha or not ra:
            raise GateRejected("sin autorización humana (INV-008)", "INTEGRITY")
        if ha["risk_authorization_id"] != ra["authorization_id"] or ra["proposal_id"] != rec["proposal"]["proposal_id"]:
            raise GateRejected("autorización de otra propuesta", "INTEGRITY")
        values = {"risk_authorization_id": ha["risk_authorization_id"], "proposal_id": ra["proposal_id"],
                  "max_quantity": ha["max_quantity"], "entry_max": ha["price_limits"]["entry_max"],
                  "stop_loss_min": ha["price_limits"]["stop_loss_min"], "valid_until_utc": ha["valid_until_utc"]}
        if Decimal(values["stop_loss_min"]) >= Decimal(values["entry_max"]):
            raise GateRejected("stop_loss_min ≥ entry_max: registro incoherente", "INTEGRITY")
        if (rec.get("auth_request") or {}).get("valid_until_utc") != ha["valid_until_utc"]:
            raise GateRejected("valid_until_utc de la solicitud y de la autorización difieren", "INTEGRITY")
        h = authorization_hash(values)
        if h != rec.get("authorization_hash"):
            raise GateRejected("hash de integridad no coincide: registro alterado", "INTEGRITY")
        audited = [e["result"].get("authorization_hash") for e in service._audit.by_operation(intent.operation_id)
                   if e["event_type"] == "HUMAN_AUTHORIZATION" and e["decision"] == "APPROVED"]
        if len(audited) != 1 or audited[0] != h:
            raise GateRejected("hash no coincide con el evento HUMAN_AUTHORIZATION auditado", "INTEGRITY")
        checks.append("integrity")
        if ha.get("authorized_by") != "OWNER" or rec.get("authorized_owner_id") != service.owner_id:
            raise GateRejected("identidad del autorizante no verificada", "INTEGRITY")
        checks.append("identity")
        if now > _parse(ha["valid_until_utc"]):
            raise GateRejected("autorización vencida (REQ-G-039)")
        checks.append("validity")
        if (intent.instrument, intent.direction) != (ha["instrument"], ha["direction"]) or \
                (intent.instrument, intent.direction) != (ra["authorized_instrument"], ra["authorized_direction"]) or \
                (intent.instrument, intent.direction) != ("BTC/USDT", "LONG"):
            raise GateRejected("instrumento o dirección distintos de lo autorizado (INV-004/005)")
        checks.append("instrument_direction")
        if not isinstance(step_size, Decimal) or not step_size.is_finite() or step_size <= 0:
            raise GateRejected("stepSize no verificable", "TRANSIENT")
        qmax = (Decimal(ha["max_quantity"]) / step_size).to_integral_value(rounding=ROUND_FLOOR) * step_size
        q = intent.quantity
        if not isinstance(q, Decimal) or not q.is_finite() or q <= 0 or q > qmax:
            raise GateRejected(f"cantidad {q} fuera de (0, {qmax}]")
        checks.append("quantity")
        entry = Decimal(ha["price_limits"]["entry_max"])
        stop = Decimal(ha["price_limits"]["stop_loss_min"])
        p = intent.price
        if not isinstance(p, Decimal) or not p.is_finite() or p <= 0 or abs(p - entry) / entry > PRICE_TOLERANCE:
            raise GateRejected("precio desviado > 0.5 % del autorizado: nueva autorización (REQ-G-P20)")
        if p > entry and q * (p - stop) * (1 + COST_RESERVE) > qmax * (entry - stop) * (1 + COST_RESERVE):
            raise GateRejected("pérdida hasta el stop excede la autorizada (INV-009, §5)")
        checks.append("price")
        locks = risk_states.active_locks()
        if locks or "POSITION_OPEN" in risk_states.states():
            raise GateRejected(f"condiciones de riesgo cambiaron: {locks or ['POSITION_OPEN']} (REQ-G-042)")
        checks.append("risk_conditions")
        _mint.token = _GATE_TOKEN
        try:
            verdict = ExecutionVerdict(str(uuid.uuid4()), intent.operation_id, ha["human_authorization_id"],
                                       ha["risk_authorization_id"], intent.instrument, intent.direction, q, p,
                                       stop, ts)
        finally:
            _mint.token = None
        new_rec = dict(rec, verdict={"verdict_id": verdict.verdict_id, "digest": verdict_digest(verdict),
                                     "consumed": False})
        store._gate_write_verdict(intent.operation_id, new_rec, ts)
        _audit(service, intent, op, ts, checks, "APPROVED", "puerta superada", verdict.verdict_id)
        return verdict
    except GateRejected as exc:
        _audit(service, intent, op, ts, checks, "REJECTED", str(exc))
        if op is not None and op["state"] == "AUTHORIZED" and exc.kind in ("MATERIAL", "INTEGRITY"):
            service._gate_invalidate(intent.operation_id, str(exc), integrity=exc.kind == "INTEGRITY")
        raise
    except Exception as exc:                  # error transitorio: Fail-Closed sin cambio de estado
        _audit(service, intent, op, ts, checks, "BLOCKED", f"{type(exc).__name__}: {exc}")
        raise GateRejected(f"FAIL_CLOSED: {exc}", "TRANSIENT") from exc


def verify_verdict(v, *, store, to_state: str, now_utc: str | None = None) -> None:
    """Única aceptación de un veredicto por la ruta de órdenes. Comprueba tipo exacto, digest
    almacenado y lo consume de forma atómica (un solo uso). `to_state` debe ser "ENTRY_PENDING"
    (gancho de IMPL-5): el consumo y la transición AUTHORIZED → ENTRY_PENDING son una sola
    escritura; consumir nunca deja la operación en AUTHORIZED."""
    if type(v) is not ExecutionVerdict:
        raise VerdictInvalid("tipo de veredicto no admitido")
    if to_state != "ENTRY_PENDING":
        raise VerdictInvalid("transición no admitida al consumir")
    op_id = object.__getattribute__(v, "operation_id")
    vid = object.__getattribute__(v, "verdict_id")
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    if not store.consume_verdict(op_id, vid, verdict_digest(v), to_state, ts,
                                str(object.__getattribute__(v, "quantity")), now_utc):
        raise VerdictInvalid("veredicto alterado, desconocido, vencido o ya consumido")


def _audit(service, intent, op, ts, checks, decision, reason, verdict_id=None):
    oid = getattr(intent, "operation_id", None)
    cid = op["record"]["proposal"]["correlation_id"] if op else f"gate-{oid}"
    service._audit.append(make_event(
        event_type="TRADE_VALIDATION", correlation_id=cid,
        causation_id=service.authorization_event_id(oid) if op else None, timestamp_utc=ts,
        inputs={"stage": "EXECUTION_GATE", "intent": {k: str(x) for k, x in vars(intent).items()}
                if type(intent) is OrderIntent else repr(intent)},
        formula="puerta de ejecución: autorización, integridad (registro y auditoría), identidad, vigencia, "
                "instrumento, dirección, cantidad, precio ±0.5 % y cota de pérdida, condiciones de riesgo",
        result={"stage": "EXECUTION_GATE", "checks_passed": checks, "verdict_id": verdict_id},
        state_before=[], state_after=[], account_source=None, operation_id=oid, decision=decision, reason=reason))
