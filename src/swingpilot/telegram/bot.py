"""Telegram Bot: autorización y avisos (FEAT-027; REQ-G-033, 038, 039; architecture.md §3.6; DEC-004 Q5).

El bot es un adaptador sobre `TelegramTransport`: Telegram NO es fuente de autoridad. Toda acción
se reenvía al backend (OperationService, RiskStateMachine), que vuelve a validar identidad, estado
y vigencia con su propia hora. Reglas del adaptador:

- Solo actúa el identificador de usuario del propietario configurado (el mismo `owner_id` que
  OperationService y RiskStateMachine), en su chat privado (chat.id == owner_id). El remitente se
  comprueba ANTES de interpretar nada: otro remitente → UNAUTHORIZED_APPROVAL_ATTEMPT, sin efecto.
  Una actualización sin remitente o de un tipo no tratado (edited_message, my_chat_member,
  channel_post…) se ignora sin evento.
- Los botones (Aprobar, Rechazar, Revocar) llevan el `operation_id`; el `message_id` del botón
  pulsado es el nonce y ESTE ADAPTADOR lo compara con el `authorization_reference` almacenado antes
  de llamar al backend (owner_response/revoke no lo reciben). Un botón de otro mensaje, de una
  operación en otro estado o pulsado tras la vigencia no tiene efecto de autorización.
- DEC-041 (Fail-Closed): sin evaluación del Risk Analyst bien formada no se envía solicitud;
  la operación pasa RISK_APPROVED → INVALIDATED y se avisa al propietario (sin MANUAL_REVIEW).
- Avisos: confirmación de salida del modo seguro, solicitudes de liberación de bloqueos (incl. la
  confirmación de EXCHANGE_DESYNC de DEC-039 y los 4 pasos de LOSS_STREAK_LOCK), liberación del
  límite mensual (cola del Risk Manager, acuse por id) y AI_BUDGET_WARNING.
- Un fallo de envío nunca pierde un aviso: todo aviso del bot se escribe primero en una bandeja
  SQLite durable (`outbox_path`) y solo se borra, por id, tras un envío correcto; sobrevive a un
  reinicio y se reintenta en `flush_notifications`.
"""
from __future__ import annotations

import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from swingpilot.operations.service import (AUTH_VALIDITY, OperationError, OperationService,
                                           UnauthorizedOwner)
from swingpilot.risk.states import RiskOwnerMismatch, RiskStateError
from swingpilot.telegram import render

_log = logging.getLogger(__name__)

APPROVE, REJECT, REVOKE, EXIT = "A", "R", "V", "X"
_ACTIONS = {APPROVE: "APPROVE", REJECT: "REJECT", REVOKE: "REVOKE", EXIT: "EXIT"}
RA_FIELDS = ("hidden_risks", "entry_stop_target_inconsistencies", "external_event_exposure",
             "operational_data_risks", "challenged_assumptions")
RA_UNAVAILABLE = "evaluación del Risk Analyst no disponible"

# Comando → (método del RiskStateMachine, descripción). Todos exigen el propietario configurado.
RISK_COMMANDS = {
    "/confirm_startup": ("confirm_startup", "salir del modo seguro"),
    "/release_manual_review": ("release_manual_review", "liberar MANUAL_REVIEW"),
    "/release_drawdown": ("release_monthly_drawdown_lock", "liberar MONTHLY_DRAWDOWN_LOCK"),
    "/confirm_desync": ("confirm_desync_release", "confirmar la liberación de EXCHANGE_DESYNC"),
}
_LOCK_PROMPTS = {"MANUAL_REVIEW": "/release_manual_review", "MONTHLY_DRAWDOWN_LOCK": "/release_drawdown",
                 "EXCHANGE_DESYNC": "/confirm_desync"}
_OUTBOX_DDL = "CREATE TABLE IF NOT EXISTS telegram_outbox (id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT NOT NULL)"


def risk_analysis_ok(analysis) -> bool:
    """DEC-041: evaluación del Risk Analyst presente y bien formada (cinco listas de texto)."""
    ra = analysis.get("risk_analysis") if isinstance(analysis, dict) else None
    return isinstance(ra, dict) and all(
        isinstance(ra.get(f), list) and all(isinstance(x, str) for x in ra[f]) for f in RA_FIELDS)


class TelegramBot:
    def __init__(self, *, service: OperationService, transport, owner_user_id: str, chat_id: str,
                 outbox_path: str | Path, analysis_lookup: Callable[[str], dict | None] | None = None,
                 exit_engine=None):
        """`analysis_lookup(correlation_id)` devuelve {"risk_analysis": cuerpo del Risk Analyst,
        "synthesis": cuerpo de Decision Synthesis} (cableado de FEAT-028). Sin él, o sin evaluación
        del Risk Analyst, no hay solicitud (DEC-041); la síntesis ausente se muestra «NO DISPONIBLE».
        `outbox_path`: base SQLite de la bandeja durable de avisos (bajo var/)."""
        if not isinstance(owner_user_id, str) or not owner_user_id.strip():
            raise ValueError("owner_user_id configurado obligatorio")
        if owner_user_id != service.owner_id or owner_user_id != service.risk_states.owner_id:
            raise ValueError("el propietario del bot difiere del configurado en el backend")
        self._svc, self._states, self._transport = service, service.risk_states, transport
        self._owner, self._chat = owner_user_id, str(chat_id)
        self._analysis = analysis_lookup
        # FEAT-034: `/exit` pide confirmación; solo en memoria (un reinicio las invalida: Fail-Closed).
        self._exit_engine = exit_engine
        self._exit_pending: dict[str, tuple[str, object]] = {}    # message_id → (operation_id, emitida)
        # FEAT-038: las órdenes de riesgo del propietario deben ser posteriores al arranque de este bot y recientes.
        self._started = int(self._svc._clock().timestamp())
        self._stale_notified: set[str] = set()
        Path(outbox_path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(outbox_path))
        with self._db:
            self._db.execute(_OUTBOX_DDL)

    def __repr__(self) -> str:
        return f"TelegramBot(chat={self._chat})"

    def close(self) -> None:
        self._db.close()

    # ------------------------------------------------------------ solicitud (DEC-041)
    def _lookup(self, correlation_id: str, authorization_id: str | None = None):
        """Consulta el análisis; con authorization_id lo exige ligado a ESA aprobación (AC-036-2)."""
        if self._analysis is None:
            return None
        if authorization_id is not None:
            how = _authorization_binding(self._analysis)
            if how == "positional":
                return self._analysis(correlation_id, authorization_id)
            if how == "keyword":
                return self._analysis(correlation_id, authorization_id=authorization_id)
        return self._analysis(correlation_id)

    def request_authorization(self, op_id: str) -> dict:
        """Punto de entrada de la solicitud: exige la evaluación del Risk Analyst ANTES de pasar a
        AWAITING_AUTH. Sin ella: RISK_APPROVED → INVALIDATED, aviso al propietario, sin MANUAL_REVIEW."""
        op = self._svc.store.get(op_id)
        if op is not None and op["state"] == "RISK_APPROVED":
            ra = op["record"]["risk_approval"]
            cid = ra["correlation_id"]
            # Fail-Closed: sin authorization_id no hay análisis ligado a la aprobación (sin respaldo por correlation_id)
            if not ra.get("authorization_id") or not risk_analysis_ok(self._lookup(cid, ra.get("authorization_id"))):
                res = self._svc.transition(op_id, "INVALIDATED", RA_UNAVAILABLE)
                self._send(f"Operación {op_id}: INVALIDATED ({RA_UNAVAILABLE}); no se envió solicitud.")
                return res
        return self._svc.request_authorization(op_id)     # el backend valida el estado

    def notify_owner(self, text: str) -> bool:
        """Aviso al propietario por la bandeja durable (FEAT-028)."""
        return self._send(text)

    # ------------------------------------------------------------ AuthorizationTransport
    def send_request(self, request: dict) -> str:
        """Lo llama OperationService con AWAITING_AUTH ya persistido. Lanza si el envío falla
        (DEC-038 Q57 lo resuelve el servicio). Defensa en profundidad de DEC-041: sin evaluación
        del Risk Analyst no envía (una llamada directa al servicio también queda bloqueada)."""
        op_id = request["operation_id"]
        rec = self._svc.store.get(op_id)["record"]
        auth_id = (rec.get("risk_approval") or {}).get("authorization_id")
        if not auth_id:                                     # Fail-Closed: sin authorization_id no se envía
            raise OperationError(RA_UNAVAILABLE)
        analysis = self._lookup(request["correlation_id"], auth_id)
        if not risk_analysis_ok(analysis):
            raise OperationError(RA_UNAVAILABLE)
        text = render.authorization_request(request, rec["proposal"], analysis)
        ref = self._transport.send_message(self._chat, text, [("Aprobar", f"{APPROVE}:{op_id}"),
                                                              ("Rechazar", f"{REJECT}:{op_id}"),
                                                              ("Revocar", f"{REVOKE}:{op_id}")])
        # Envío correcto: un fallo del acuse no es un fallo de envío. Los avisos siguen en la cola
        # del Risk Manager y se re-entregan en flush_notifications (re-entrega tolerada).
        try:
            self._ack([n.get("id") for n in request.get("notifications") or [] if n.get("id")])
        except Exception as exc:                                  # noqa: BLE001
            _log.warning("acuse de avisos tras la solicitud %s falló: %s", op_id, type(exc).__name__)
        return ref

    # ------------------------------------------------------------ entrada
    def handle_update(self, update: dict) -> dict:
        """Procesa una actualización de la Bot API (callback_query o message). Devuelve el efecto."""
        cq = update.get("callback_query") if isinstance(update, dict) else None
        msg = cq if isinstance(cq, dict) else (update.get("message") if isinstance(update, dict) else None)
        if not isinstance(msg, dict):
            return self._none("actualización no tratada: ignorada")
        frm = msg.get("from")
        sender_raw = frm.get("id") if isinstance(frm, dict) else None
        if sender_raw is None or str(sender_raw) == "":
            return self._none("actualización sin remitente: ignorada")
        sender = str(sender_raw)
        # 1) remitente, antes de interpretar nada (datos malformados incluidos)
        if sender != self._owner:
            return self._unauthorized(sender, *self._describe(cq, msg))
        # 2) chat privado del propietario (defensa en profundidad)
        chat = ((cq.get("message") or {}) if cq else msg).get("chat") or {}
        if str(chat.get("id", "")) != self._owner:
            return self._none("chat distinto del privado del propietario: ignorada")
        if cq:
            kind, _, op_id = str(cq.get("data", "")).partition(":")
            ref = str((cq.get("message") or {}).get("message_id", ""))
            if kind not in _ACTIONS or not op_id:
                return self._none("botón desconocido")
            if kind == EXIT:
                return self._confirm_exit(op_id, ref)
            return self._button(sender, op_id, kind, ref)
        cmd, *args = (str(msg.get("text", "")).split() or [""])
        if (cmd in RISK_COMMANDS and not args or cmd == "/loss_step" and len(args) == 1) and not self._fresh(msg):
            return self._stale(cmd, msg)
        self._stale_notified.discard(cmd)
        if cmd == "/revoke" and len(args) == 1:
            return self._revoke(sender, args[0])
        if cmd == "/exit" and len(args) == 1:
            return self._request_exit(args[0])
        if cmd in RISK_COMMANDS and not args:
            return self._call_risk(cmd, RISK_COMMANDS[cmd][1],
                                   lambda: getattr(self._states, RISK_COMMANDS[cmd][0])(sender))
        if cmd == "/loss_step" and len(args) == 1:
            return self._call_risk("/loss_step", f"paso {args[0]} de LOSS_STREAK_LOCK",
                                   lambda: self._states.record_loss_streak_step(args[0], sender))
        return self._none("comando no reconocido")

    def _fresh(self, msg: dict) -> bool:
        """`message.date` entero (no bool), no anterior al arranque, dentro de AUTH_VALIDITY y sin futuro (>60 s)."""
        date = msg.get("date")
        if type(date) is not int:
            return False
        now = self._svc._clock().timestamp()
        return date >= self._started and now - date <= AUTH_VALIDITY.total_seconds() and date - now <= 60

    def _stale(self, cmd: str, msg: dict) -> dict:
        """Orden de riesgo reenviada, antigua o sin fecha válida: sin efecto, evento de auditoría y un aviso por orden."""
        date = msg.get("date")
        self._svc.record_rejected_command(cmd, "STALE_OWNER_COMMAND", {
            "command": cmd, "message_date": date if type(date) is int else None,
            "bot_started": self._started})
        if cmd not in self._stale_notified:
            self._stale_notified.add(cmd)
            self._send("comando anterior al arranque/bloqueo ignorado; reenvíalo")
        return self._none("comando anterior al arranque o fuera de vigencia: ignorado")

    @staticmethod
    def _describe(cq, msg) -> tuple[str | None, str]:
        """Operación y acción de una actualización ajena, solo para el evento de seguridad."""
        if cq:
            kind, _, op_id = str(cq.get("data", "")).partition(":")
            return (op_id or None), _ACTIONS.get(kind, "CALLBACK")
        cmd, *args = (str(msg.get("text", "")).split() or [""])
        if cmd == "/revoke" and len(args) == 1:
            return args[0], "REVOKE"
        if cmd == "/exit" and len(args) == 1:
            return args[0], "EXIT"
        return None, (cmd or "MESSAGE")

    def _button(self, sender: str, op_id: str, kind: str, ref: str) -> dict:
        action = _ACTIONS[kind]
        op = self._svc.store.get(op_id)
        req = (op or {}).get("record", {}).get("auth_request") or {}
        valid = ("AWAITING_AUTH", "AUTHORIZED") if kind == REVOKE else ("AWAITING_AUTH",)
        if op is None or op["state"] not in valid or str(req.get("authorization_reference")) != ref:
            self._try_disable(ref)
            return self._none("botón vencido o de otro mensaje: sin efecto")
        if kind == REVOKE:
            return self._do_revoke(sender, op_id, ref)
        try:
            res = self._svc.owner_response(op_id, sender, kind == APPROVE)   # el backend re-valida todo
        except UnauthorizedOwner:
            return {"effect": "none", "reason": "UNAUTHORIZED_APPROVAL_ATTEMPT"}
        except OperationError as exc:
            return self._none(f"rechazado por el backend: {exc}")
        if res["state"] == "AUTH_EXPIRED":
            self._try_disable(ref)
            self._send(f"La solicitud de {op_id} venció; la respuesta no tuvo efecto (AUTH_EXPIRED).")
            return {"effect": "none", "reason": "AUTH_EXPIRED", "state": "AUTH_EXPIRED"}
        if res["state"] != "AUTHORIZED":
            self._try_disable(ref)                # AUTHORIZED conserva el botón Revocar
        self._send(f"Operación {op_id}: {res['state']}.")
        return {"effect": action, "state": res["state"]}

    def _revoke(self, sender: str, op_id: str) -> dict:
        op = self._svc.store.get(op_id)
        if op is None or op["state"] not in ("AWAITING_AUTH", "AUTHORIZED"):
            return self._none("nada que revocar")
        return self._do_revoke(sender, op_id,
                               str((op["record"].get("auth_request") or {}).get("authorization_reference", "")))

    def _do_revoke(self, sender: str, op_id: str, ref: str) -> dict:
        try:
            res = self._svc.revoke(op_id, sender)
        except (UnauthorizedOwner, OperationError) as exc:
            return self._none(f"rechazado por el backend: {exc}")
        self._try_disable(ref)
        self._send(f"Operación {op_id} revocada: {res['state']}.")
        return {"effect": "REVOKE", "state": res["state"]}

    # ------------------------------------------------------------ salida manual (FEAT-034, DEC-044 Q66)
    def _exit_ready(self, op_id: str) -> str | None:
        """Motivo de rechazo, o None. El backend decide; el mensaje de Telegram no es autoridad."""
        if self._exit_engine is None:
            return "salida manual no disponible"
        op = self._svc.store.get(op_id)
        if op is None:
            return "operación desconocida"
        if op["state"] != "POSITION_OPEN":
            return f"la operación está {op['state']}, no POSITION_OPEN"
        return None

    def _request_exit(self, op_id: str) -> dict:
        reason = self._exit_ready(op_id)
        if reason:
            self._send(f"Salida manual de {op_id} rechazada: {reason}.")
            return self._none(reason)
        for ref, (pending_op, _) in list(self._exit_pending.items()):
            if pending_op == op_id:                   # una sola confirmación vigente por operación
                del self._exit_pending[ref]
                self._try_disable(ref)
        ref = self._transport.send_message(
            self._chat, f"Confirma la venta a mercado de TODA la posición de {op_id}. "
                        f"La confirmación vence en {int(AUTH_VALIDITY.total_seconds() // 60)} min.",
            [("Confirmar salida", f"{EXIT}:{op_id}")])
        self._exit_pending[str(ref)] = (op_id, self._svc._clock())
        return {"effect": "EXIT_CONFIRMATION", "state": "POSITION_OPEN"}

    def _confirm_exit(self, op_id: str, ref: str) -> dict:
        entry = self._exit_pending.get(ref)
        if entry is None or entry[0] != op_id:         # no es la confirmación de esta operación: no se toca
            return self._none("confirmación desconocida, usada o de otro mensaje: sin efecto")
        del self._exit_pending[ref]                    # de un solo uso: una repetición no tiene efecto
        self._try_disable(ref)
        if self._svc._clock() - entry[1] > AUTH_VALIDITY:
            self._send(f"La confirmación de salida de {op_id} venció; sin efecto.")
            return self._none("confirmación vencida")
        reason = self._exit_ready(op_id)               # el backend vuelve a validar el estado
        if reason:
            self._send(f"Salida manual de {op_id} rechazada: {reason}.")
            return self._none(reason)
        done = self._exit_engine.request_manual_exit(op_id, "TELEGRAM")
        self._send(f"Operación {op_id}: salida manual {'enviada' if done else 'no completada'}.")
        return {"effect": "EXIT", "state": self._svc.store.get(op_id)["state"]} if done else self._none(
            "salida no completada")

    def _call_risk(self, cmd: str, what: str, fn) -> dict:
        try:
            fn()
        except RiskOwnerMismatch:
            return {"effect": "none", "reason": "UNAUTHORIZED_APPROVAL_ATTEMPT"}
        except RiskStateError as exc:
            self._send(f"{what}: rechazado por el backend ({exc}).")
            return self._none(str(exc))
        self._send(f"Hecho: {what}.")
        return {"effect": cmd}

    def _unauthorized(self, sender: str, op_id: str | None, action: str) -> dict:
        """REQ-G-033 / TC-SEC-007: sin efecto y un evento de seguridad. Acceso solo vía
        report_unauthorized (O2 FEAT-028); sin acceso privado a _check_owner ni _emit."""
        try:
            self._svc.report_unauthorized(op_id, sender, action)
        except UnauthorizedOwner:
            pass
        return {"effect": "none", "reason": "UNAUTHORIZED_APPROVAL_ATTEMPT"}

    @staticmethod
    def _none(reason: str) -> dict:
        return {"effect": "none", "reason": reason}

    # ------------------------------------------------------------ avisos salientes
    def expire_and_notify(self) -> list[str]:
        """REQ-G-039: vence con la hora del backend, desactiva botones y avisa al propietario.
        AWAITING_AUTH → AUTH_EXPIRED y AUTHORIZED → INVALIDATED llevan avisos distintos."""
        refs = {o: str((self._svc.store.get(o)["record"].get("auth_request") or {})
                       .get("authorization_reference", ""))
                for o in self._svc.store.in_states(("AWAITING_AUTH", "AUTHORIZED"))}
        expired = self._svc.expire_due()
        for op_id in expired:
            self._try_disable(refs.get(op_id, ""))
            if self._svc.store.get(op_id)["state"] == "AUTH_EXPIRED":
                self._send(f"La solicitud de {op_id} venció sin respuesta; los botones ya no tienen efecto.")
            else:
                self._send(f"Operación {op_id}: autorización vencida sin ejecutarse (INVALIDATED).")
        return expired

    def request_safe_mode_exit(self) -> bool:
        if not self._states.safe_mode:
            return False
        return self._send("Arranque en modo seguro (REQ-G-038). Tras revisar la reconciliación, "
                          "confirma con /confirm_startup.")

    def request_lock_releases(self) -> list[str]:
        """Solicitudes de liberación de los bloqueos que exigen al propietario."""
        sent = []
        states = self._states.states()
        for cause, cmd in _LOCK_PROMPTS.items():
            if cause in states and self._send(f"{cause} activo. Para liberarlo: {cmd}"):
                sent.append(cause)
        step = self._states.loss_streak_next_step()
        if step and self._send(f"LOSS_STREAK_LOCK activo. Siguiente paso: /loss_step {step}"):
            sent.append("LOSS_STREAK_LOCK")
        return sent

    def notify_budget_warning(self, month: str, spent: float, threshold: float, cap: float) -> bool:
        return self._send(render.budget_warning(month, spent, threshold, cap))

    def pending_outbox(self) -> list[str]:
        return [r[0] for r in self._db.execute("SELECT text FROM telegram_outbox ORDER BY id")]

    def flush_notifications(self) -> int:
        """Envía los avisos pendientes (bandeja durable y cola del Risk Manager). Cada aviso se
        retira, por id, solo tras su envío correcto. Devuelve cuántos avisos se entregaron."""
        delivered = 0
        for row_id, text in self._db.execute("SELECT id, text FROM telegram_outbox ORDER BY id").fetchall():
            if not self._deliver(text):
                return delivered
            self._outbox_ack(row_id)
            delivered += 1
        pending = self._states.pending_notifications()
        if pending and self._deliver("\n".join(render.notification(n) for n in pending)):
            self._ack([n["id"] for n in pending if n.get("id")])
            delivered += len(pending)
        return delivered

    # ------------------------------------------------------------ utilidades
    def _ack(self, ids: list[str]) -> None:
        if ids:
            self._states.ack_notifications(ids)

    def _outbox_ack(self, row_id: int) -> None:
        with self._db:
            self._db.execute("DELETE FROM telegram_outbox WHERE id=?", (row_id,))

    def _deliver(self, text: str) -> bool:
        try:
            self._transport.send_message(self._chat, text)
            return True
        except Exception:                                         # noqa: BLE001
            return False

    def _send(self, text: str) -> bool:
        """Escribe el aviso en la bandeja durable ANTES de enviarlo; lo borra por id tras el envío
        correcto. Un fallo (o una caída entre ambos pasos) lo deja para flush_notifications."""
        with self._db:
            row_id = self._db.execute("INSERT INTO telegram_outbox(text) VALUES (?)", (text,)).lastrowid
        if not self._deliver(text):
            return False
        self._outbox_ack(row_id)
        return True

    def _try_disable(self, ref: str) -> None:
        if ref:
            try:
                self._transport.disable_buttons(self._chat, ref)
            except Exception:                                     # noqa: BLE001
                pass                      # sin efecto en la autoridad: el backend ignora el botón


def _authorization_binding(fn) -> str | None:
    """Cómo recibe `fn` el authorization_id: "positional" (2.º posicional o *args), "keyword" (solo-por-nombre
    `authorization_id` o **kwargs) o None (solo acepta correlation_id, o no se puede inspeccionar)."""
    import inspect
    try:
        params = list(inspect.signature(fn).parameters.values())
    except (TypeError, ValueError):
        return None
    if any(p.kind is p.VAR_POSITIONAL for p in params) or sum(
            p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD) for p in params) >= 2:
        return "positional"
    if any(p.kind is p.VAR_KEYWORD or (p.kind is p.KEYWORD_ONLY and p.name == "authorization_id")
           for p in params):
        return "keyword"
    return None


def _accepts_authorization_id(fn) -> bool:
    return _authorization_binding(fn) is not None


def analysis_from_store(event_store) -> Callable[..., dict | None]:
    """Crea el `analysis_lookup(correlation_id)` cableado al EventStore (O3 FEAT-028; DEC-041; F5).

    Devuelve {"risk_analysis": payload_de_RISK_ANALYSIS_COMPLETED,
              "synthesis": payload_de_DECISION_SYNTHESIS_COMPLETED_o_None}
    o None si no existe evaluación válida para el ÚLTIMO RISK_APPROVED del correlation_id."""

    def lookup(correlation_id: str, authorization_id: str | None = None) -> dict | None:
        msgs = event_store.get_chain(correlation_id).messages
        # F5: usar el ÚLTIMO RISK_APPROVED, nunca el primer RISK_ANALYSIS_COMPLETED del cid.
        ra_approved = next(
            (m for m in reversed(msgs) if m["message_type"] == "RISK_APPROVED"),
            None,
        )
        if ra_approved is None:
            return None
        # AC-036-2: con authorization_id, el ÚLTIMO RISK_APPROVED debe ser esa aprobación (falla cerrado).
        if authorization_id is not None and (
                ra_approved.get("payload") or {}).get("authorization_id") != authorization_id:
            return None
        # Buscar RISK_ANALYSIS_COMPLETED causalmente enlazado al RISK_APPROVED
        ra_msg = next(
            (m for m in msgs
             if m["message_type"] == "RISK_ANALYSIS_COMPLETED"
             and m.get("causation_id") == ra_approved["message_id"]),
            None,
        )
        if ra_msg is None or ra_msg.get("payload", {}).get("status") != "COMPLETED":
            return None
        synth_msg = next((m for m in msgs if m["message_type"] == "DECISION_SYNTHESIS_COMPLETED"), None)
        return {"risk_analysis": ra_msg["payload"], "synthesis": synth_msg["payload"] if synth_msg else None}

    return lookup


def budget_warning_notifier(store, bot: TelegramBot) -> Callable[[str, float], None]:
    """Callback para AIBudget.on_warning: registra AI_BUDGET_WARNING en el EventStore (como antes)
    y lo envía por Telegram (deuda FEAT-006). Un fallo de envío deja el aviso para reintento."""
    from swingpilot.ai.budget import MONTHLY_CAP_USD, WARNING_THRESHOLD_USD, budget_warning_emitter

    record = budget_warning_emitter(store)

    def emit(month: str, spent: float) -> None:
        record(month, spent)
        bot.notify_budget_warning(month, spent, WARNING_THRESHOLD_USD, MONTHLY_CAP_USD)
    return emit


__all__ = ["TelegramBot", "budget_warning_notifier", "risk_analysis_ok", "RISK_COMMANDS", "RA_UNAVAILABLE"]
