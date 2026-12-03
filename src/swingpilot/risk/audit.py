"""Construcción de eventos de auditoría §6 y reconstrucción de decisiones (FEAT-025).

Los valores decimales se guardan en `inputs`/`result` como cadenas exactas (reproducibles);
los campos de cabecera numéricos (`equity`, `risk_budget`, ...) se guardan como número
por compatibilidad con el esquema de §6, o null si no aplican.
"""
from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from swingpilot.audit.event_store import RISK_AUDIT_EVENT_TYPES

COMPONENT = "RISK_MANAGER"
COMPONENT_VERSION = "1.0.0"
POLICY_VERSION = "1.0.0"       # RISK_POLICY.md «Versión 1.0»
RISK_RULES_VERSION = "1.0.0"


def jsonable(v: Any) -> Any:
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, dict):
        return {k: jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [jsonable(x) for x in v]
    return v


def _num(v: Decimal | None) -> float | None:
    return None if v is None else float(v)


def make_event(*, event_type: str, correlation_id: str, causation_id: str | None,
               timestamp_utc: str, inputs: dict, formula: str, result: dict,
               state_before: list[str], state_after: list[str], account_source: str | None,
               operation_id: str | None = None, decision: str | None = None, reason: str = "",
               equity: Decimal | None = None, risk_budget: Decimal | None = None,
               effective_risk: Decimal | None = None, position_size: Decimal | None = None,
               actor: str = COMPONENT, component_version: str = COMPONENT_VERSION,
               policy_version: str = POLICY_VERSION) -> dict:
    if event_type not in RISK_AUDIT_EVENT_TYPES:
        raise ValueError(f"event_type no permitido: {event_type!r}")
    if decision not in (None, "APPROVED", "REJECTED", "BLOCKED"):
        raise ValueError(f"decision no permitida: {decision!r}")
    return {
        "audit_event_id": str(uuid.uuid4()),
        "correlation_id": correlation_id,
        "causation_id": causation_id,
        "event_type": event_type,
        "timestamp_utc": timestamp_utc,
        "component": COMPONENT,
        "component_version": component_version,
        "inputs": jsonable(inputs),
        "formula_applied": formula,
        "result": jsonable(result),
        "risk_manager_state_before": list(state_before),
        "risk_manager_state_after": list(state_after),
        "policy_version": policy_version,
        "operation_id": operation_id,
        "account_source": account_source,
        "equity": _num(equity),
        "risk_budget": _num(risk_budget),
        "effective_risk": _num(effective_risk),
        "position_size": _num(position_size),
        "decision": decision,
        "reason": reason,
        "actor": actor,
    }


def reconstruct_decision(events: list[dict]) -> dict:
    """Reconstruye la decisión de una propuesta a partir de sus registros (TC-SEC-004,
    REQ-G-030 criterio 16): equity, presupuesto, sizing (incluida la reducción por saldo),
    verificaciones y resultado final. Falla si los registros no permiten reconstruirla."""
    by_type: dict[str, list[dict]] = {}
    for e in events:
        by_type.setdefault(e["event_type"], []).append(e)
    final = (by_type.get("TRADE_VALIDATION") or []) + (by_type.get("TRADE_REJECTION") or [])
    if len(final) != 1:
        raise ValueError(f"se esperaba una decisión final, hay {len(final)}")
    fin = final[0]
    eq = (by_type.get("EQUITY_UPDATE") or [None])[-1]
    budget = (by_type.get("RISK_BUDGET_CALCULATION") or [None])[-1]
    sizing = by_type.get("POSITION_SIZING") or []
    return {
        "decision": fin["decision"],
        "result": fin["result"].get("result"),
        "reasons": fin["result"].get("reasons", []),
        "checks": fin["result"].get("checks", []),
        "equity_usdt": eq["result"]["equity_usdt"] if eq else None,
        "risk_budget_usdt": budget["result"]["risk_budget_usdt"] if budget else None,
        "sizing_steps": [s["result"] for s in sizing],
        "account_source": fin["account_source"],
        "policy_version": fin["policy_version"],
        "component_version": fin["component_version"],
    }
