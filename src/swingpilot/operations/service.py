"""Operación previa a la ejecución y backend de autorización (FEAT-026; REQ-G-032, 037, 038, 039, 043).

PROPOSED → RISK_APPROVED | RISK_REJECTED → AWAITING_AUTH → AUTHORIZED | AUTH_REJECTED | AUTH_EXPIRED |
INVALIDATED. Cada transición se persiste ANTES de su acción externa (enviar la solicitud) y emite
OPERATION_STATE_CHANGED; una transición no listada se rechaza, se registra y activa MANUAL_REVIEW
(Fail-Closed). El transporte (Telegram) es una interfaz: FEAT-027 aporta el real.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Callable, Protocol

from swingpilot.contracts import new_message
from swingpilot.operations.gate import authorization_hash
from swingpilot.operations.store import (ALLOWED, POSITION_STATES, PRE_EXECUTION, SINGLE_ACTIVE, EvaluationView,
                                         OperationStore)
from swingpilot.risk.audit import make_event

_log = logging.getLogger(__name__)

AUTH_VALIDITY = timedelta(minutes=30)        # REQ-G-039
# Productor/consumidor según el catálogo §2 (api_contracts.md).
_SOURCES = {"STARTUP_RECONCILIATION_COMPLETED": ("execution_engine", "audit"),
            "OPERATION_STATE_CHANGED": ("execution_engine", "audit"),
            "AUTHORIZATION_INVALIDATED": ("execution_engine", "audit"),
            "AUTHORIZATION_EXPIRED": ("authorization_backend", "telegram_bot"),
            "UNAUTHORIZED_APPROVAL_ATTEMPT": ("telegram_bot", "audit"),
            "ORDER_SUBMITTED": ("execution_engine", "binance"),
            "ORDER_PARTIALLY_FILLED": ("execution_engine", "portfolio_manager"),
            "ORDER_FILLED": ("execution_engine", "portfolio_manager"),
            "ORDER_CANCELLED": ("execution_engine", "portfolio_manager"),
            "ORDER_REJECTED": ("execution_engine", "audit"),
            "STOP_ORDER_PLACED": ("execution_engine", "audit"),
            "STOP_ORDER_REPLACED": ("execution_engine", "audit"),
            "STOP_ORDER_FAILED": ("execution_engine", "telegram_bot"),
            "PROTECTIVE_CLOSE_SUBMITTED": ("execution_engine", "audit")}


_FILLS = ("ORDER_FILLED", "ORDER_PARTIALLY_FILLED")
_SUBMISSIONS = ("ORDER_SUBMITTED", "STOP_ORDER_PLACED", "STOP_ORDER_REPLACED", "PROTECTIVE_CLOSE_SUBMITTED")


class OperationError(RuntimeError):
    pass


class UnauthorizedOwner(OperationError):
    pass


class AuthorizationTransport(Protocol):
    def send_request(self, request: dict) -> str:
        """Envía la solicitud de autorización; devuelve la referencia del mensaje. Lanza si falla."""


def _iso(dt: datetime) -> str:
    if not isinstance(dt, datetime) or dt.tzinfo is None:
        raise OperationError("reloj sin zona horaria")
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


class OperationService:
    def __init__(self, *, store: OperationStore, risk_manager_factory: Callable, risk_states, audit_store,
                 message_store, transport: AuthorizationTransport | None = None,
                 clock: Callable[[], datetime], owner_id: str, run_mode: str):
        """`risk_manager_factory(operation_store_view)` construye el RiskManager de una evaluación;
        debe recibir siempre run_mode (obligación FEAT-023/025, desviación 10).
        `transport`: puede quedar None y cablearse después con `wire_bot` (O1 FEAT-028)."""
        if run_mode not in ("PAPER", "LIVE"):
            raise ValueError(f"modo no admitido para operaciones: {run_mode!r}")
        if not isinstance(owner_id, str) or not owner_id.strip():
            raise ValueError("owner_id configurado obligatorio")
        if audit_store is None or message_store is None:
            raise ValueError("audit_store y message_store obligatorios")
        self.store, self._rm_factory, self.risk_states = store, risk_manager_factory, risk_states
        self._audit, self._messages, self._transport = audit_store, message_store, transport
        self._clock, self.owner_id, self.run_mode = clock, owner_id, run_mode

    def wire_bot(self, bot: AuthorizationTransport) -> None:
        """Cablea el TelegramBot como transporte; solo llamable antes del primer uso (O1 FEAT-028)."""
        if self._transport is not None:
            raise OperationError("transporte ya cableado; wire_bot solo puede llamarse una vez")
        if getattr(bot, "_svc", None) is not self:
            raise OperationError("wire_bot: el bot está cableado a un servicio distinto")
        self._transport = bot

    def report_unauthorized(self, op_id: str | None, owner_id: str, action: str) -> None:
        """Punto de acceso público para registrar intentos de autorización no autorizados (O2 FEAT-028)."""
        self._check_owner(op_id, owner_id, action)

    def record_rejected_command(self, action: str, reason: str, inputs: dict) -> None:
        """Evento de auditoría de una orden de Telegram rechazada sin cambio de estado (FEAT-038)."""
        self._audit.append(make_event(
            event_type="HUMAN_AUTHORIZATION", correlation_id="telegram-intake", causation_id=None,
            timestamp_utc=_iso(self._clock()), inputs=inputs, formula="intake de Telegram (FEAT-038)",
            result={"effect": "none", "action": action}, state_before=self.risk_states.states(),
            state_after=self.risk_states.states(), account_source=None, operation_id=None,
            decision="REJECTED", reason=reason, actor="AUTHORIZATION_BACKEND"))

    # ------------------------------------------------------------ transiciones
    def _transition(self, op_id: str, to_state: str, reason: str, update: dict | None = None,
                    *, restart: bool = False) -> dict:
        """`restart=True` solo desde startup_invalidate: admite PROPOSED → INVALIDATED (DEC-040, A1=B)."""
        ts = _iso(self._clock())
        op = self.store.get(op_id)
        frm = op["state"] if op else None
        restart_ok = restart and frm == "PROPOSED" and to_state == "INVALIDATED"
        if op is None or (to_state not in ALLOWED.get(frm, ()) and not restart_ok):
            self._reject_transition(op_id, frm, to_state, ts)
        if to_state == "ENTRY_PENDING":
            self._reject_transition(op_id, frm, to_state, ts,
                                    "solo la puerta de ejecución consume hacia ENTRY_PENDING (DEC-038 Q53)")
        if to_state in SINGLE_ACTIVE and any(o != op_id for o in self.store.in_states(SINGLE_ACTIVE)):
            self._reject_transition(op_id, frm, to_state, ts, "otra operación activa (INV-003, regla 4)")
        rec = dict(op["record"])
        rec.update(update or {})
        self.store.write_transition(op_id, frm, to_state, rec, reason, ts)   # persistir antes de actuar
        self._emit("OPERATION_STATE_CHANGED", rec, {"operation_id": op_id, "previous_state": frm,
                                                    "new_state": to_state, "reason": reason})
        return {"operation_id": op_id, "state": to_state, "record": rec}

    def _reject_transition(self, op_id, frm, to_state, ts, why="transición no listada (REQ-G-037)"):
        if self.store.get(op_id) is not None:
            self.store.record_rejected_transition(op_id, frm, to_state, why, ts)
        self.risk_states.on_unlisted_transition(op_id, str(frm), to_state)
        raise OperationError(f"{op_id}: {frm}→{to_state} rechazada: {why}; MANUAL_REVIEW")

    def transition(self, op_id: str, to_state: str, reason: str) -> dict:
        """Entrada genérica (p. ej. IMPL-5); valida contra la tabla de REQ-G-037."""
        return self._transition(op_id, to_state, reason)

    def event_exists(self, op_id: str, mtype: str, client_order_id: str) -> bool:
        """¿Consta ya un evento `mtype` de esa orden? (dedup de eventos faltantes tras una caída)"""
        op = self.store.get(op_id)
        cid = op["record"].get("proposal", {}).get("correlation_id") if op else None
        if not cid:
            return False
        return any(m["message_type"] == mtype and m["payload"].get("client_order_id") == client_order_id
                   for m in self._messages.get_chain(cid).messages)

    def _emit(self, mtype: str, rec: dict, payload: dict) -> None:
        p = rec.get("proposal", {})
        source, destination = _SOURCES[mtype]
        cid = p.get("correlation_id")
        # REQ-G-061/062, data_flow.md §5: causa propia del evento; sin una determinada o registrada,
        # los eventos de la operación cuelgan de su TRADE_PROPOSAL
        chain = self._messages.get_chain(cid).messages if cid else []
        cause = self._flow_cause(mtype, payload, chain) or self._proposal_message_id(p, chain)
        msg = new_message(source=source, destination=destination, message_type=mtype,
                          data_timestamp_utc=_iso(self._clock()), payload=payload, status="COMPLETED",
                          correlation_id=cid, causation_id=cause)
        self._messages.append(msg)

    # ------------------------------------------------------------ causalidad (solo trazabilidad)
    # Ninguna de estas consultas lanza: sin padre registrado devuelven None y la operación no cambia.
    @staticmethod
    def _last_message_id(chain: list, types: tuple, key: str, values) -> str | None:
        return next((m["message_id"] for m in reversed(chain)
                     if m["message_type"] in types and m["payload"].get(key) in values), None)

    def _proposal_message_id(self, proposal: dict, chain: list | None = None) -> str | None:
        """E9: el TRADE_PROPOSAL registrado de la propuesta."""
        try:
            if chain is None:
                chain = self._messages.get_chain(proposal["correlation_id"]).messages
            return self._last_message_id(chain, ("TRADE_PROPOSAL",), "proposal_id", (proposal.get("proposal_id"),))
        except Exception as exc:
            _log.error("causa no consultable (%s)", type(exc).__name__)
            return None

    def authorization_event_id(self, op_id: str) -> str | None:
        """E12: el registro §6 de la autorización humana aprobada de la operación (único)."""
        try:
            found = [e["audit_event_id"] for e in self._audit.by_operation(op_id)
                     if e["event_type"] == "HUMAN_AUTHORIZATION" and e["decision"] == "APPROVED"]
        except Exception as exc:
            _log.error("operación %s: autorización no consultable (%s)", op_id, type(exc).__name__)
            return None
        return found[0] if len(found) == 1 else None

    def entry_fill_message_id(self, op_id: str, chain: list | None = None) -> str | None:
        """E14: el último evento de ejecución de la compra de entrada."""
        try:
            if chain is None:
                cid = self.store.get(op_id)["record"]["proposal"]["correlation_id"]
                chain = self._messages.get_chain(cid).messages
            entry = {i["client_order_id"] for i in self.store.order_intents(op_id)}
            return self._last_message_id(chain, _FILLS, "client_order_id", entry)
        except Exception as exc:
            _log.error("operación %s: causa no consultable (%s)", op_id, type(exc).__name__)
            return None

    def _flow_cause(self, mtype: str, payload: dict, chain: list) -> str | None:
        """data_flow.md §5: E13←E12, E14←E13, E15←E14."""
        op_id, order_id = payload.get("operation_id"), payload.get("client_order_id")
        if not op_id:
            return None
        try:
            if mtype == "ORDER_SUBMITTED":          # solo la compra de entrada sigue a la autorización
                entry = {i["client_order_id"] for i in self.store.order_intents(op_id)}
                return self.authorization_event_id(op_id) if order_id in entry else None
            if mtype in _FILLS:                     # el evento que envió esa orden (o su pareja OCO)
                sent = self._last_message_id(chain, _SUBMISSIONS, "client_order_id", (order_id,))
                if sent:
                    return sent
                pairs = {i["pair_id"] for i in self.store.exit_intents(op_id)
                         if i["client_order_id"] == order_id and i["pair_id"]}
                return self._last_message_id(chain, _SUBMISSIONS, "client_order_id", pairs)
            if mtype == "STOP_ORDER_PLACED":
                return self.entry_fill_message_id(op_id, chain)
        except Exception as exc:
            _log.error("operación %s: causa de %s no consultable (%s)", op_id, mtype, type(exc).__name__)
        return None

    def _risk_approved_message_id(self, rec: dict) -> str | None:
        """E10: el RISK_APPROVED registrado de la operación."""
        try:
            chain = self._messages.get_chain(rec["proposal"]["correlation_id"]).messages
            return self._last_message_id(chain, ("RISK_APPROVED",), "authorization_id",
                                         (rec["risk_approval"]["authorization_id"],))
        except Exception as exc:
            _log.error("causa no consultable (%s)", type(exc).__name__)
            return None

    def _audit_human(self, op_id, rec, decision, reason, inputs, result):
        self._audit.append(make_event(
            event_type="HUMAN_AUTHORIZATION", correlation_id=rec["proposal"]["correlation_id"],
            causation_id=self._risk_approved_message_id(rec) or self._proposal_message_id(rec["proposal"]),
            timestamp_utc=_iso(self._clock()),
            inputs=inputs, formula="autorización humana §5 (REQ-G-039, INV-008)", result=result,
            state_before=self.risk_states.states(), state_after=self.risk_states.states(),
            account_source=None, operation_id=op_id, decision=decision, reason=reason, actor="AUTHORIZATION_BACKEND"))

    def _check_owner(self, op_id: str, owner_id: str, action: str) -> None:
        if owner_id == self.owner_id:
            return
        op = self.store.get(op_id)
        rec = op["record"] if op else {"proposal": {}}
        self._emit("UNAUTHORIZED_APPROVAL_ATTEMPT", rec, {"operation_id": op_id, "action": action,
                                                          "sender_id": str(owner_id)})
        if op:
            self._audit_human(op_id, rec, "REJECTED", "UNAUTHORIZED_APPROVAL_ATTEMPT",
                              {"action": action, "sender_id": str(owner_id)}, {"effect": "none"})
        raise UnauthorizedOwner(f"remitente no autorizado para {action}")

    # ------------------------------------------------------------ flujo
    def submit(self, proposal: dict) -> dict:
        """TRADE_PROPOSAL → operación PROPOSED → evaluación del Risk Manager con operation_id real.
        Verifica divergencia de posición antes de crear la operación (O7 FEAT-028)."""
        self.check_position_divergence()
        op_id = str(uuid.uuid4())
        self.store.create(op_id, proposal, _iso(self._clock()))
        rm = self._rm_factory(EvaluationView(self.store, op_id))
        if getattr(rm, "_mode", None) is None:
            raise OperationError("RiskManager sin run_mode (cableado de producción)")
        cause = self._proposal_message_id(proposal)
        out = rm.evaluate(proposal, operation_id=op_id, **({"cause_event_id": cause} if cause else {}))
        if out["result"] == "RISK_APPROVED":
            return self._transition(op_id, "RISK_APPROVED", "RISK_APPROVED", {"risk_approval": out})
        return self._transition(op_id, "RISK_REJECTED", out["reasons"][0]["description"], {"risk_rejection": out})

    def request_authorization(self, op_id: str) -> dict:
        """RISK_APPROVED → AWAITING_AUTH (persistido) → envío. Hora del backend leída justo antes.
        No llamar directamente: usar bot.request_authorization (O3 FEAT-028)."""
        if self._transport is None:
            raise OperationError("transporte no cableado; usa wire_bot antes de request_authorization")
        op = self.store.get(op_id)
        if op is None or op["state"] != "RISK_APPROVED":
            self._reject_transition(op_id, op and op["state"], "AWAITING_AUTH", _iso(self._clock()))
        ra = op["record"]["risk_approval"]
        sent_at = self._clock()
        valid_until = _iso(sent_at + AUTH_VALIDITY)
        request = {"operation_id": op_id, "risk_authorization_id": ra["authorization_id"],
                   "proposal_id": ra["proposal_id"], "correlation_id": ra["correlation_id"],
                   "instrument": ra["authorized_instrument"], "direction": ra["authorized_direction"],
                   "max_quantity": ra["authorized_quantity_max"],
                   "price_limits": {"entry_max": ra["authorized_entry_price_max"],
                                    "stop_loss_min": ra["authorized_stop_loss_min"]},
                   "risk_calculations": ra["risk_calculations"], "request_sent_utc": _iso(sent_at),
                   "valid_until_utc": valid_until,
                   "notifications": self.risk_states.pending_notifications()}
        # (1) persistir antes de enviar: si falla, no hay envío (TC-REC-003 variante IMPL-4)
        self._transition(op_id, "AWAITING_AUTH", "solicitud de autorización", {"auth_request": request})
        try:
            ref = self._transport.send_request(request)
        except Exception as exc:
            # DEC-038 Q57: INVALIDATED, sin bloqueo nuevo; aviso en el siguiente envío correcto
            self.risk_states.on_authorization_send_failure(op_id)
            return self._transition(op_id, "INVALIDATED", f"fallo de envío de la solicitud: {exc}")
        op = self.store.get(op_id)
        rec = dict(op["record"])
        rec["auth_request"] = dict(rec["auth_request"], authorization_reference=str(ref))
        self.store.update_record(op_id, "AWAITING_AUTH", rec, "authorization_reference de la solicitud enviada",
                                 _iso(self._clock()))
        return {"operation_id": op_id, "state": "AWAITING_AUTH", "record": rec}

    def owner_response(self, op_id: str, owner_id: str, approve: bool) -> dict:
        self._check_owner(op_id, owner_id, "APPROVE" if approve else "REJECT")
        op = self.store.get(op_id)
        if op is None or op["state"] != "AWAITING_AUTH":
            self._reject_transition(op_id, op and op["state"], "AUTHORIZED" if approve else "AUTH_REJECTED",
                                    _iso(self._clock()))
        rec = op["record"]
        req = rec["auth_request"]
        now = self._clock()                                       # hora del backend (TC-AUTH-002)
        if now > _parse(req["valid_until_utc"]):
            res = self._transition(op_id, "AUTH_EXPIRED", "respuesta tras la vigencia (REQ-G-039)")
            self._emit("AUTHORIZATION_EXPIRED", rec, {"operation_id": op_id, "valid_until_utc": req["valid_until_utc"]})
            self._audit_human(op_id, rec, "REJECTED", "AUTH_EXPIRED", {"approve": approve}, {"state": "AUTH_EXPIRED"})
            return res
        if not approve:
            res = self._transition(op_id, "AUTH_REJECTED", "rechazo del propietario")
            self._audit_human(op_id, rec, "REJECTED", "AUTH_REJECTED", {"approve": False}, {"state": "AUTH_REJECTED"})
            return res
        ha = {"human_authorization_id": str(uuid.uuid4()), "risk_authorization_id": req["risk_authorization_id"],
              "correlation_id": req["correlation_id"], "authorized_by": "OWNER",
              "authorization_timestamp_utc": _iso(now), "valid_until_utc": req["valid_until_utc"],
              "instrument": req["instrument"], "direction": req["direction"],
              "max_quantity": str(Decimal(repr(req["max_quantity"]))),
              "price_limits": {"entry_max": str(Decimal(repr(req["price_limits"]["entry_max"]))),
                               "stop_loss_min": str(Decimal(repr(req["price_limits"]["stop_loss_min"])))},
              "authorization_channel": "TELEGRAM",
              "authorization_reference": req.get("authorization_reference")}
        h = authorization_hash({"risk_authorization_id": ha["risk_authorization_id"], "proposal_id": req["proposal_id"],
                                "max_quantity": ha["max_quantity"], "entry_max": ha["price_limits"]["entry_max"],
                                "stop_loss_min": ha["price_limits"]["stop_loss_min"],
                                "valid_until_utc": ha["valid_until_utc"]})
        if any(o != op_id for o in self.store.in_states(SINGLE_ACTIVE)):   # DEC-040 D3=B
            res = self._transition(op_id, "INVALIDATED", "otra operación activa (INV-003)")
            self._emit("AUTHORIZATION_INVALIDATED", rec, {"operation_id": op_id, "reason": "INV-003"})
            self._audit_human(op_id, rec, "REJECTED", "INV-003", {"approve": True}, {"state": "INVALIDATED"})
            return res
        res = self._transition(op_id, "AUTHORIZED", "autorización del propietario",
                               {"human_authorization": ha, "authorization_hash": h, "authorized_owner_id": owner_id})
        self._audit_human(op_id, rec, "APPROVED", "AUTHORIZED", {"approve": True},
                          {"human_authorization": ha, "authorization_hash": h})
        return res

    def expire_due(self) -> list[str]:
        """AWAITING_AUTH con vigencia vencida → AUTH_EXPIRED (hora del backend)."""
        now, out = self._clock(), []
        for op_id in self.store.in_states(("AWAITING_AUTH", "AUTHORIZED")):
            op = self.store.get(op_id)
            rec = op["record"]
            if now > _parse(rec["auth_request"]["valid_until_utc"]):
                if op["state"] == "AWAITING_AUTH":
                    self._transition(op_id, "AUTH_EXPIRED", "vigencia de 30 min vencida")
                    self._emit("AUTHORIZATION_EXPIRED", rec, {"operation_id": op_id})
                else:   # AUTHORIZED no tiene transición a AUTH_EXPIRED: se invalida y libera la regla 4
                    self._transition(op_id, "INVALIDATED", "autorización vencida sin ejecución")
                    self._emit("AUTHORIZATION_INVALIDATED", rec, {"operation_id": op_id, "reason": "EXPIRED"})
                out.append(op_id)
        return out

    def _gate_invalidate(self, op_id: str, reason: str, *, integrity: bool) -> None:
        """Rechazo material de la puerta → INVALIDATED; integridad/identidad → además MANUAL_REVIEW."""
        rec = self.store.get(op_id)["record"]
        self._transition(op_id, "INVALIDATED", f"puerta de ejecución: {reason}")
        self._emit("AUTHORIZATION_INVALIDATED", rec, {"operation_id": op_id, "reason": reason})
        if integrity:
            self.risk_states.on_failure_with_preserved_state(op_id, "AUTHORIZED", f"puerta: {reason}")

    def revoke(self, op_id: str, owner_id: str) -> dict:
        self._check_owner(op_id, owner_id, "REVOKE")
        op = self.store.get(op_id)
        if op is None or op["state"] not in ("AWAITING_AUTH", "AUTHORIZED"):
            self._reject_transition(op_id, op and op["state"], "INVALIDATED", _iso(self._clock()))
        res = self._transition(op_id, "INVALIDATED", "revocación del propietario")
        self._emit("AUTHORIZATION_INVALIDATED", op["record"], {"operation_id": op_id, "reason": "OWNER_REVOCATION"})
        self._audit_human(op_id, op["record"], "REJECTED", "OWNER_REVOCATION", {"owner_id": owner_id},
                          {"state": "INVALIDATED"})
        return res

    def startup_invalidate(self) -> list[str]:
        """REQ-G-038 (parte): al arrancar, todo estado previo a la ejecución → INVALIDATED, sin reenvío."""
        out = []
        for op_id in self.store.in_states(PRE_EXECUTION):
            op = self.store.get(op_id)
            self._transition(op_id, "INVALIDATED", f"reinicio en {op['state']} (REQ-G-038)", restart=True)
            if op["state"] in ("AWAITING_AUTH", "AUTHORIZED"):
                self._emit("AUTHORIZATION_INVALIDATED", op["record"], {"operation_id": op_id, "reason": "RESTART"})
            out.append(op_id)
        return out

    def check_position_divergence(self) -> bool:
        """POSITION_OPEN de la máquina de estados frente al almacén de operaciones; divergencia →
        MANUAL_REVIEW (obligación FEAT-024/026). Devuelve True si hay divergencia."""
        machine = "POSITION_OPEN" in self.risk_states.states()
        stored = self.store.in_states(POSITION_STATES)
        if machine == bool(stored) and len(stored) <= 1:
            return False
        self.risk_states.on_failure_with_preserved_state(
            stored[0] if stored else "-", "DIVERGENCE",
            f"POSITION_OPEN en la máquina={machine}; operaciones con posición={stored}")
        return True
