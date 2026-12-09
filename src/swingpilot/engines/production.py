"""Orquestación de producción Fases 4-6 (FEAT-028; AC-028-1/2; O1-O7; architecture.md §7 filas 4-6).

Conecta el DecisionCycle (Fases 1-4, E1-E9) con el OperationService (Fase 5-6): por cada
TRADE_PROPOSAL emitida, ejecuta la cadena completa submit → RISK_APPROVED → Risk Analyst
(consultivo) → bot.request_authorization → puerta de ejecución.

Dependencias inyectadas (proveedor de cuenta, transporte, reloj, almacenes). Sin red,
LLM real, Telegram real, Binance ni órdenes. Sin proveedor de cuenta → Fail-Closed (INV-012).
El planificador de proceso continuo es de IMPL-5.
"""
from __future__ import annotations

import logging
from decimal import Decimal
from typing import Callable

from swingpilot.contracts import derive_message

_log = logging.getLogger(__name__)


def _iso(dt) -> str:
    if dt.tzinfo is None:
        raise ValueError("reloj sin zona horaria")
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


class ProductionCycle:
    """Orquesta Fases 4-6 con dependencias inyectadas (FEAT-028; O1-O7).

    Parámetros obligatorios:
    - service: OperationService ya cableado con el bot vía wire_bot (O1).
    - bot: TelegramBot cableado en service.
    - orchestrator: AIOrchestrator para run_risk_analysis (Fase 5 consultiva).
    - account_provider: fuente del equity para on_equity_update (O6).
    - risk_states: RiskStateMachine; risk_states y run_mode siempre presentes (O5).
    - messages: EventStore compartido con el bot y el orchestrator.
    - clock: Callable[[], datetime] inyectable.
    - decision_cycle: DecisionCycle opcional para las Fases 1-4 (E1-E9).

    El modo de ejecución es siempre `service.run_mode`.
    """

    def __init__(self, *, service, bot, orchestrator, account_provider, risk_states,
                 messages, clock: Callable, decision_cycle=None):
        self._svc = service
        self._bot = bot
        self._orch = orchestrator
        self._account = account_provider
        self._states = risk_states
        self._messages = messages
        self._clock = clock
        self._run_mode = service.run_mode
        self._cycle = decision_cycle
        self._last_equity_month: str | None = None
        self._started: bool = False
        self.last_regime_state = None          # estado de régimen del último ciclo (AC-036-2)

    def startup(self) -> list[str]:
        """Arranque: invalida operaciones previas (REQ-G-038).
        El modo seguro lo gestiona RiskStateMachine (startup_invalidate ya lo llama el servicio)."""
        result = self._svc.startup_invalidate()
        self._started = True
        return result

    def process_proposal(self, proposal_message: dict) -> dict | None:
        """Por mensaje TRADE_PROPOSAL completo (CycleReport.normalization.proposal_message):

        1. O6: on_equity_update en el primer ciclo del mes; dato no verificable → continúa a submit
           para que el Risk Manager rechace Fail-Closed (INV-012).
        2. submit (O7: check_position_divergence automático en submit).
        3. Si RISK_APPROVED: emitir y persistir mensaje RISK_APPROVED en el almacén.
        4. run_risk_analysis (fase 5 consultiva).
        5. bot.request_authorization (única entrada de la solicitud, DEC-041).
        Cualquier excepción entre RISK_APPROVED y AWAITING_AUTH → INVALIDATED + aviso (DEC-041).
        """
        if not self._started:
            raise RuntimeError("startup() no fue llamado antes de process_proposal (Fail-Closed)")
        if proposal_message.get("message_type") != "TRADE_PROPOSAL":
            raise ValueError("process_proposal exige el mensaje TRADE_PROPOSAL completo")
        proposal = proposal_message["payload"]

        now_month = self._clock().strftime("%Y-%m")
        if self._last_equity_month != now_month:
            equity_mxn = self._equity_mxn()
            if equity_mxn is not None:
                self._states.on_equity_update(equity_mxn)
                self._last_equity_month = now_month
            # else: continúa a submit; el RM rechaza en check 8 si no hay baseline (INV-012)

        op = self._svc.submit(proposal)
        if op["state"] != "RISK_APPROVED":
            return op

        op_id = op["operation_id"]
        try:
            ra = op["record"]["risk_approval"]
            risk_approved_msg = derive_message(
                proposal_message, source="risk_manager", destination="risk_analyst",
                message_type="RISK_APPROVED",
                data_timestamp_utc=proposal_message["data_timestamp_utc"],
                timeframe=proposal_message["timeframe"],
                payload=ra, status="COMPLETED",
            )
            self._messages.append(risk_approved_msg)

            self._orch.run_risk_analysis(
                risk_approved_msg, proposal,
                system_state={"states": self._states.states()})
            # run_risk_analysis siempre emite RISK_ANALYSIS_COMPLETED (incluso en error);
            # bot.request_authorization valida la evaluación vía DEC-041 y maneja el caso ERROR.

            return self._bot.request_authorization(op_id)

        except Exception as exc:
            return self._abort(op_id, exc)

    def _abort(self, op_id: str, exc: Exception) -> dict:
        """DEC-041: INVALIDATED + aviso al propietario, sin MANUAL_REVIEW. Solo se registran los
        tipos de excepción: sus mensajes podrían contener secretos."""
        cause = type(exc).__name__
        _log.error("operación %s: error en la cadena RISK_APPROVED (%s)", op_id, cause)
        try:
            # ya INVALIDATED: repetir la transición sería no listada y activaría MANUAL_REVIEW
            if self._svc.store.get(op_id)["state"] != "INVALIDATED":
                self._svc.transition(op_id, "INVALIDATED", f"error inesperado en cadena RISK_APPROVED: {cause}")
            text = f"Operación {op_id}: INVALIDATED (error inesperado: {cause}); sin MANUAL_REVIEW (DEC-041)."
        except Exception as failure:
            _log.error("operación %s: no se pudo invalidar (%s)", op_id, type(failure).__name__)
            text = f"Operación {op_id}: quedó SIN INVALIDAR tras un error inesperado ({cause}); revísala."
        try:
            self._bot.notify_owner(text)
        except Exception as failure:
            _log.error("operación %s: no se pudo avisar al propietario (%s)", op_id, type(failure).__name__)
        return self._svc.store.get(op_id)

    def run_cycle(self, market_input, *, block: str | None = None, position=None,
                  regime_state=None) -> dict | None:
        """Ejecuta DecisionCycle (E1-E9) en el modo del servicio y, si PROPOSAL_EMITTED,
        process_proposal."""
        if self._cycle is None:
            raise RuntimeError("sin DecisionCycle; usa process_proposal directamente")
        if not self._started:
            raise RuntimeError("startup() no fue llamado antes de run_cycle (Fail-Closed)")
        extra = {} if regime_state is None else {"regime_state": regime_state}
        rep = self._cycle.run(market_input, mode=self._run_mode, block=block, position=position, **extra)
        self.last_regime_state = getattr(rep, "regime_state", None) or self.last_regime_state
        if rep.outcome != "PROPOSAL_EMITTED" or rep.normalization is None:
            return None
        return self.process_proposal(rep.normalization.proposal_message)

    def tick(self) -> None:
        """Tick invocable (IMPL-5 programa el planificador continuo):
        expire_and_notify, flush_notifications, check_position_divergence (O7)."""
        if not self._started:
            raise RuntimeError("startup() no fue llamado antes de tick (Fail-Closed)")
        self._bot.expire_and_notify()
        self._bot.flush_notifications()
        self._svc.check_position_divergence()

    def build_order_and_gate(self, operation_id: str, instrument: str, direction: str,
                              quantity: Decimal, price: Decimal, *, step_size: Decimal):
        """Única función que construye el OrderIntent y llama execution_gate (fase 6b).
        No consume el veredicto: ENTRY_PENDING es de IMPL-5."""
        if not self._started:
            raise RuntimeError("startup() no fue llamado antes de build_order_and_gate (Fail-Closed)")
        from swingpilot.operations.gate import OrderIntent, execution_gate
        intent = OrderIntent(
            operation_id=operation_id,
            instrument=instrument,
            direction=direction,
            quantity=quantity,
            price=price,
        )
        return execution_gate(intent, service=self._svc, step_size=step_size)

    def _equity_mxn(self) -> Decimal | None:
        """Equity MXN = (Cash + BTC×Precio) × FX, con la misma validación que el RM (F1).
        Dato no verificable → None (el llamador continúa a submit; RM rechaza Fail-Closed)."""
        from swingpilot.risk.manager import _check_account, RiskConfig
        try:
            now = self._clock()
            acct = _check_account(self._account, now, self._run_mode, RiskConfig())
            market_value = acct.btc_total * acct.price_btc_usdt
            equity = acct.cash_usdt + market_value
            if equity <= 0:
                return None
            return equity * acct.fx_usdt_mxn
        except Exception:
            return None


def build_production(*, service, bot, orchestrator, account_provider, risk_states,
                     messages, clock: Callable, decision_cycle=None,
                     ai_stack=None) -> ProductionCycle:
    """Punto de composición F3 FEAT-028: cablea servicio↔bot, opcionally wire_budget_bot, llama startup().

    Parámetros:
    - service: OperationService sin transporte cableado aún.
    - bot: TelegramBot construido sobre este service.
    - ai_stack: AIStack opcional; si presente, cablea el notificador de presupuesto al bot.
    """
    if service.risk_states is not risk_states:
        raise ValueError("el servicio usa otro risk_states")
    if decision_cycle is not None and decision_cycle.risk_states is not risk_states:
        raise ValueError("el DecisionCycle usa otro risk_states")
    service.wire_bot(bot)
    if ai_stack is not None:
        from swingpilot.telegram.bot import budget_warning_notifier
        ai_stack.budget.wire_on_warning(budget_warning_notifier(ai_stack.store, bot))
    pc = ProductionCycle(
        service=service, bot=bot, orchestrator=orchestrator,
        account_provider=account_provider, risk_states=risk_states,
        messages=messages, clock=clock,
        decision_cycle=decision_cycle,
    )
    pc.startup()
    return pc
