"""Ciclo de decisión Fase 1 → Fase 4 hasta E9 (FEAT-022; data_flow.md §1 y §5; architecture.md §7 fila 3).

E1 ANALYSIS_REQUESTED → E2 REGIME_CLASSIFIED → E3 ML_INFERENCE_COMPLETED → E4 STRATEGY_CANDIDATE |
NO_SETUP (+ STRATEGY_EXIT_SIGNAL / STOP_ADJUSTMENT_REQUESTED) → [Fase 3: E5..E7] → [Fase 4: E8]
→ E9 TRADE_PROPOSAL normalizada, o PROPOSAL_NORMALIZATION_REJECTED si la síntesis es inconsistente
con el candidato o la propuesta queda fuera de §4.1 (B.10; CR-019). El ciclo termina en E9: sin Risk Manager, sin autorizaciones ni
órdenes (DEC-017 condición 6; IMPL-4/IMPL-5).

- Todos los eventos comparten `correlation_id` y se registran en el EventStore.
- La Fase 3/4 la ejecuta el AI Orchestrator existente; en pruebas, con un adaptador de fixtures
  (sin costo). Las corridas reales con LLM solo se hacen a petición del propietario (DEC-017 Q47).
- El contexto del Market Analyst se arma con las velas cerradas del `MarketInput`; los
  indicadores los entrega quien llama (no hay indicadores aprobados por contrato para §3.1). El
  contexto macro llega vacío hasta resolver CR-017.
"""
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from swingpilot.ai.budget import AIBudget
from swingpilot.ai.ledger import (GATED_MAX_TOKENS, REPO_DECISIONS_DIR, LedgerRefused, LLMRunLedger,
                                  worst_case_cycle_usd)
from swingpilot.ai.orchestrator import AIOrchestrator
from swingpilot.ai.provider import AIProviderAdapter
from swingpilot.audit import EventStore
from swingpilot.contracts import new_message
from swingpilot.market_data.candles import ms_to_iso

from .common import MarketInput
from .ml import MLEngine
from .normalizer import NormalizationResult, normalize
from .regime import RegimeEngine, RegimeState
from .strategy import OpenPosition, StrategyEngine


@dataclass
class CycleReport:
    correlation_id: str
    events: list[dict] = field(default_factory=list)
    outcome: str = "NOT_RUN"           # NO_SETUP | STRATEGY_ENGINE_ERROR | AI_* | PROPOSAL_EMITTED | PROPOSAL_REJECTED | NO_PROPOSAL
    normalization: NormalizationResult | None = None
    regime_state: RegimeState | None = None
    llm_calls: int = 0
    # QAC-07 (DEC-035 anexo p.6, aclaración): snapshot_id + SHA-256 del manifiesto de las velas usadas, ligados
    # al ciclo por correlation_id. Fuera de `data_refs` y del EventStore (ambos con esquema contratado).
    snapshot_binding: dict | None = None
    ledger: dict | None = None         # corrida real controlada por el libro (AC-022-6): reserva y uso

    def types(self) -> list[str]:
        return [m["message_type"] for m in self.events]


def market_context(market: MarketInput, *, bars_per_timeframe: int,
                   indicators: Callable[[MarketInput], dict] | None = None) -> dict:
    """api_contracts.md §3.1: solo velas cerradas; `bars_per_timeframe` lo fija quien llama."""
    ohlcv = {tf: [{"timestamp": ms_to_iso(c.open_time), "open": c.open, "high": c.high, "low": c.low,
                   "close": c.close, "volume": c.volume} for c in market.bars(tf)[-bars_per_timeframe:]]
             for tf in ("D1", "H4", "H1")}
    return {"asset": "BTC/USDT", "timeframes": ["D1", "H4", "H1"], "ohlcv": ohlcv,
            "indicators": indicators(market) if indicators else {"D1": {}, "H4": {}, "H1": {}},
            "data_source": "binance"}


class DecisionCycle:
    def __init__(self, regime: RegimeEngine, ml: MLEngine, strategy: StrategyEngine,
                 orchestrator: AIOrchestrator, store: EventStore, *, bars_per_timeframe: int,
                 indicators: Callable[[MarketInput], dict] | None = None, risk_states=None):
        """`risk_states` (RiskStateMachine, FEAT-024): en PAPER y LIVE su conjunto de bloqueos rige el
        control previo a la Fase 3 (REQ-G-096 (3), DEC-038 Q56); en RESEARCH no se consulta."""
        if orchestrator._store is not store:
            raise ValueError("el orquestador debe registrar en el mismo EventStore que el ciclo")
        self.regime, self.ml, self.strategy, self.orch, self.store = regime, ml, strategy, orchestrator, store
        self.bars_per_timeframe = bars_per_timeframe
        self.indicators = indicators
        self.risk_states = risk_states

    def _record(self, rep: CycleReport, *msgs: dict) -> None:
        for m in msgs:
            self.store.append(m)
            rep.events.append(m)

    def run(self, market: MarketInput, *, mode: str, block: str | None = None,
            position: OpenPosition | None = None, regime_state: RegimeState = RegimeState(),
            macro_context: dict | None = None) -> CycleReport:
        tf = self.strategy.signal_timeframe
        e1 = new_message(source="trading_engine", destination="ai_orchestrator", message_type="ANALYSIS_REQUESTED",
                         data_timestamp_utc=market.data_timestamp(tf), timeframe=tf, status="COMPLETED",
                         payload={"market_context": market_context(market, bars_per_timeframe=self.bars_per_timeframe,
                                                                   indicators=self.indicators),
                                  "macro_context": macro_context or {"news_sources": [], "macro_data": {},
                                                                     "time_window": None}})
        rep = CycleReport(e1["correlation_id"])
        if market.snapshot_id is not None:
            rep.snapshot_binding = {"correlation_id": rep.correlation_id, "snapshot_id": market.snapshot_id,
                                    "manifest_sha256": market.snapshot_manifest_sha256}
        self._record(rep, e1)
        e2, rep.regime_state = self.regime.run(e1, market, regime_state)
        e3 = self.ml.run(e1, market)
        self._record(rep, e2, e3)
        if block is None and mode in ("PAPER", "LIVE") and self.risk_states is None:
            block = "DATA_UNAVAILABLE"             # sin estado del Risk Manager no hay ventana abierta
        elif block is None and mode in ("PAPER", "LIVE"):
            try:
                block = self.risk_states.pre_phase3_block()
            except Exception:                      # estado no verificable → Fail-Closed (INV-012)
                block = "DATA_UNAVAILABLE"
        phase2 = self.strategy.run(e2, e3, market, mode=mode, block=block, position=position)
        self._record(rep, *phase2)
        e4 = phase2[-1]
        if e4["message_type"] == "NO_SETUP":
            rep.outcome = "NO_SETUP"
            return rep
        if e4["status"] != "COMPLETED":
            rep.outcome = "STRATEGY_ENGINE_ERROR"
            return rep
        res = self.orch.run_cycle(e1, [e2, e3, e4])   # el orquestador registra E5..E8 en el mismo store
        rep.llm_calls = len(res.outputs)                 # una salida por agente invocado
        rep.events.extend(res.events)
        if res.outcome != "COMPLETED":
            rep.outcome = f"AI_{res.outcome}"
            return rep
        e8 = next(m for m in res.events if m["message_type"] == "DECISION_SYNTHESIS_COMPLETED")
        rep.normalization = normalize(e4, e8)
        if rep.normalization.proposal_message is not None:
            self._record(rep, rep.normalization.proposal_message)
            rep.outcome = "PROPOSAL_EMITTED"
        elif rep.normalization.rejection_message is not None:      # B.10 (CR-019): rechazo registrado en E9
            self._record(rep, rep.normalization.rejection_message)
            rep.outcome = "PROPOSAL_REJECTED"
        else:
            rep.outcome = "NO_PROPOSAL"
        return rep


class _GatedBudget:
    """`budget` del adaptador en una corrida controlada: delega en la reserva del ciclo; sin reserva, ninguna
    llamada cabe (Fail-Closed)."""

    def __init__(self):
        self.reservation = None

    def try_reserve(self, model, max_input_tokens, max_output_tokens):
        r = self.reservation
        return None if r is None else r.try_reserve(model, max_input_tokens, max_output_tokens)

    def release(self, rid):
        self.reservation.release(rid)

    def settle_estimated(self, rid, agent):
        return self.reservation.settle_estimated(rid, agent)

    def input_token_bound(self, agent, system, user_content, schema):
        r = self.reservation
        return None if r is None else r.input_token_bound(agent, system, user_content, schema)

    def settle(self, rid, agent, model, input_tokens, output_tokens):
        return self.reservation.settle(rid, agent, model, input_tokens, output_tokens)


def run_ledger_gated_cycle(*, run_ref: str, ledger: LLMRunLedger, monthly_budget: AIBudget,
                           client_factory: Callable[[], Any], regime: RegimeEngine, ml: MLEngine,
                           strategy: StrategyEngine, store: EventStore, market: MarketInput, mode: str,
                           bars_per_timeframe: int, indicators: Callable[[MarketInput], dict] | None = None,
                           precheck: Callable[[], str | None] | None = None,
                           leak_check: Callable[[str], bool] | None = None,
                           redact: Callable[[str], str] | None = None,
                           decisions_dir: Path = REPO_DECISIONS_DIR, block: str | None = None,
                           position: OpenPosition | None = None, regime_state: RegimeState = RegimeState(),
                           macro_context: dict | None = None, risk_states=None) -> CycleReport:
    """Única vía de una corrida REAL con LLM del ciclo E1..E9 (FEAT-022 AC-022-6; DEC-035 §2).

    1. Petición explícita del propietario por corrida: `run_ref` debe constar en docs/decisions como
       `AUTORIZA: CORRIDA-LLM <run_ref>` y se consume una sola vez. Si no: LedgerRefused, sin construir el
       cliente (cero red).
    2. Adaptador con tope de salida de 8000 tokens (solo aquí) y presupuesto = reserva del ciclo.
    3. Tras la Fase 2 y antes de la Fase 3: reserva atómica del peor caso en el libro (USD 0.50 acumulado) y
       comprobación del margen mensual (USD 5). Si no cabe: ciclo BLOCKED con el código del libro, cero
       llamadas.
    4. Al terminar (también por error): se libera lo no usado (CLOSE) y `CycleReport.ledger` informa
       reserva y uso.
    Modelos y effort sin cambios (AC-022-7)."""
    ledger.consume_authorization(run_ref, decisions_dir)
    gated = _GatedBudget()
    adapter = AIProviderAdapter(client_factory(), budget=gated, max_tokens=GATED_MAX_TOKENS, leak_check=leak_check)
    info: dict = {"run_ref": run_ref, "max_tokens": GATED_MAX_TOKENS}

    def gate(request: dict, phase2: list[dict]) -> str | None:
        est = worst_case_cycle_usd(request, phase2, max_tokens=GATED_MAX_TOKENS)
        info["worst_case_usd"] = est
        try:
            gated.reservation = ledger.reserve_cycle(request["correlation_id"], run_ref, est, monthly_budget)
        except LedgerRefused as exc:
            info["refused"] = exc.code
            return exc.code
        return None

    orch = AIOrchestrator(adapter, store, precheck=precheck, redact=redact, cycle_gate=gate)
    cyc = DecisionCycle(regime, ml, strategy, orch, store, bars_per_timeframe=bars_per_timeframe,
                        indicators=indicators, risk_states=risk_states)
    try:
        rep = cyc.run(market, mode=mode, block=block, position=position, regime_state=regime_state,
                      macro_context=macro_context)
    finally:
        if gated.reservation is not None:
            gated.reservation.close()
    if gated.reservation is not None:
        info.update(reserved_usd=gated.reservation.reserved_usd, used_usd=gated.reservation.used_usd,
                    released_usd=max(gated.reservation.reserved_usd - gated.reservation.used_usd, 0.0),
                    overruns=gated.reservation.overruns, cap_reached=gated.reservation.cap_reached)
    info["ledger_committed_usd"] = ledger.committed_usd()
    rep.ledger = info
    return rep
