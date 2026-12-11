"""TC-AC-03, TC-AC-04 y TC-AC-15 hasta ORDER_FILLED (test_plan.md §9; IMPL-5, FEAT-014/022).

Composición de producción Paper (`build_paper_runtime`) con dobles en DecisionCycle (estrategia, LLM),
fuentes de mercado, Telegram y reloj. Cadena: E1..E9 → Risk Manager → Risk Analyst → aprobación del
propietario → puerta de ejecución → exchange simulado → ORDER_FILLED. Sin red; SINTÉTICO.

Las aserciones se hacen sobre los almacenes REABIERTOS desde disco tras cerrar el proceso.
"""
import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests" / "unit"))

from swingpilot.ai import AGENT_MODELS, AIOrchestrator, AIProviderAdapter  # noqa: E402
from swingpilot.ai.prompts import PROMPTS  # noqa: E402
from swingpilot.audit import EventStore  # noqa: E402
from swingpilot.audit.event_store import RiskAuditStore  # noqa: E402
from swingpilot.contracts import validate_message  # noqa: E402
from swingpilot.engines import paper_runner as R  # noqa: E402
from swingpilot.engines.common import MarketInput  # noqa: E402
from swingpilot.engines.cycle import DecisionCycle  # noqa: E402
from swingpilot.engines.ml import MLEngine  # noqa: E402
from swingpilot.engines.regime import RegimeEngine  # noqa: E402
from swingpilot.engines.strategy import EntryEvaluation, EntryProposal, StrategyEngine  # noqa: E402
from swingpilot.market_data.candles import Candle, interval_ms  # noqa: E402
from swingpilot.ml.registry import ModelRegistry  # noqa: E402
from swingpilot.operations import OperationStore  # noqa: E402
from swingpilot.paper.account import initialize_paper_account  # noqa: E402
from swingpilot.paper.market import Candle as MinuteCandle, Filters, Quote  # noqa: E402
from swingpilot.risk.audit import RISK_RULES_VERSION  # noqa: E402
from test_orchestrator import RoutingClient, synthesis  # noqa: E402

OWNER = "owner-ac"
NOW = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
LLM_AGENTS = ("market_analyst", "macro_analyst", "strategy_analyst", "decision_synthesis", "risk_analyst")
RISK_ANALYST_BODY = {
    "sources": ["fixtures"], "missing_data": [], "status": "COMPLETED",
    "hidden_risks": ["sin liquidez en diciembre"], "entry_stop_target_inconsistencies": [],
    "external_event_exposure": ["FOMC"], "operational_data_risks": [], "challenged_assumptions": [],
    "advisory_only": True,
}


# ----------------------------------------------------------------- dobles
class _Sources:
    def __init__(self, price="55000"):
        self.price, self.now, self.candles = D(price), NOW, []
    def price_btc_usdt(self): return Quote(self.price, self.now)
    def fx_usdt_mxn(self): return Quote(D("20"), self.now)
    def fx_usdt_mxn_at(self, when): return Quote(D("20"), self.now)
    def instrument_filters(self): return Filters(D("0.00001"), D("0.00001"), D("5"), self.now)
    def closed_candles(self, since): return self.candles


class _Transport:
    def __init__(self): self.sent, self.updates = [], []
    def get_updates(self):
        out, self.updates = self.updates, []
        return out
    def send_message(self, chat, text, buttons=None):
        self.sent.append({"text": text, "buttons": buttons})
        return str(len(self.sent))
    def disable_buttons(self, chat, ref): pass


class _FakeStrategy:
    strategy_id, version, family, status = "S1", "1.0.0", "TREND_FOLLOWING", "APPROVED"
    experiment_ref, signal_timeframe, required_regimes = "EXP-1", "H4", None

    def evaluate_entry(self, mk, regime, ml):
        return EntryEvaluation(EntryProposal(
            conditions=[{"condition_id": "c1", "description": "test", "timeframe": "H4",
                         "observed_value": 1.0, "threshold": 0.5, "operator": ">", "satisfied": True}],
            entry_zone={"min": 54500.0, "max": 55500.0}, entry_reference_price=55000.0,
            stop_loss={"price": 54000.0, "method": "TEST", "parameters": {}},
            exit_mechanism={"type": "STOP_LOSS", "trigger_condition": "precio ≤ stop",
                            "execution_method": "stop en Binance", "failure_procedure": "cierre protector"},
            invalidation_conditions=["cierre bajo la zona"]))

    def evaluate_exit(self, mk, pos): return None
    def trailing_stop(self, mk, pos): return None


def _market_input():
    day, hour = 86_400_000, 3_600_000
    server = 1_700_000_000_000 // day * day + 300 * day + 5 * hour + 7

    def series(interval, n):
        iv = interval_ms(interval)
        first = (server // iv) * iv - n * iv
        return [Candle(interval, t, t + iv - 1, p, p + 100, p - 100, p + 50, 5.0)
                for k in range(n) for t, p in [(first + k * iv, 55000.0 + k % 20)]]

    return MarketInput({"D1": series("1d", 60), "H4": series("4h", 60), "H1": series("1h", 60)},
                       source="snapshot", server_time_ms=server, snapshot_id="SNAP-AC")


def _synth_from_candidate(inp):
    ids = [v["analysis_id"] for v in inp["context"]["inputs"].values()]
    c = inp["context"]["phase2"]["strategy_candidate"][0]
    return synthesis(ids, "TRADE_PROPOSAL", {
        "asset": "BTC/USDT", "direction": "LONG", "entry_zone": c["entry_zone"],
        "stop_loss": c["stop_loss"]["price"], "take_profit": None, "strategy_id": c["strategy_id"],
        "strategy_version": c["strategy_version"], "rationale": "señal H4", "conflicting_signals": [],
        "uncertainty_notes": "ninguna"})


# ----------------------------------------------------------------- ciclo completo
def _run_cycle(tmp, *, price="55000", after=None):
    """Un ciclo Paper completo hasta ORDER_FILLED (y `after`); devuelve lo releído de disco."""
    data = tmp / "data"
    messages = EventStore(tmp / "messages.db")
    audit = RiskAuditStore(tmp / "audit.db")
    transport = _Transport()
    sources = _Sources(price)
    client = RoutingClient(decision_synthesis=_synth_from_candidate, risk_analyst=RISK_ANALYST_BODY)
    orch = AIOrchestrator(AIProviderAdapter(client, sleep=lambda s: None), messages)

    class _NoExperiments:
        def eligible_state(self, eid): return None

    decision_cycle = DecisionCycle(
        RegimeEngine(), MLEngine(ModelRegistry(tmp / "ml.db", _NoExperiments())),
        StrategyEngine([_FakeStrategy()]), orch, messages, bars_per_timeframe=30)
    pending = [_market_input()]

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(StrategyEngine, "_et10", lambda self, approved: {
            (s.strategy_id, s.version): {"result": "ELIGIBLE", "nature": None, "causes": {}} for s in approved})
        rt = R.build_paper_runtime(
            data_dir=data, owner_id=OWNER, chat_id=OWNER, clock=lambda: sources.now, sources=sources,
            transport=transport, audit_store=audit, message_store=messages, orchestrator=orch,
            decision_cycle=decision_cycle, cycle_input=lambda: pending.pop() if pending else None)
        try:
            decision_cycle.risk_states = rt.states          # el estado nace dentro del runtime
            initialize_paper_account(rt.exchange, sources, audit, lambda: NOW)
            rt.start()
            rt.states.confirm_startup(OWNER)
            rt.run_once()                                   # E1..E9 → RM → RA → solicitud
            (op_id,) = rt.service.store.in_states(("AWAITING_AUTH",))
            assert not rt.exchange.fills()                  # nada se ejecuta sin aprobación
            ref = rt.service.store.get(op_id)["record"]["auth_request"]["authorization_reference"]
            transport.updates.append({"callback_query": {
                "id": "cq1", "from": {"id": OWNER}, "data": f"A:{op_id}",
                "message": {"message_id": ref, "chat": {"id": OWNER}}}})
            rt.run_once()                                   # aprobación → puerta → exchange
            assert not rt.degraded
            if after:
                after(rt, sources, op_id)
                assert not rt.degraded
            fills = rt.exchange.fills()
        finally:
            rt.close()

    # reapertura: solo lo persistido
    messages2, audit2 = EventStore(tmp / "messages.db"), RiskAuditStore(tmp / "audit.db")
    store = OperationStore(data / "operations.db")
    op = store.get(op_id)
    cid = op["record"]["proposal"]["correlation_id"]
    chain = messages2.get_chain(cid)
    with sqlite3.connect(tmp / "messages.db") as db:
        every = [json.loads(r[0]) for r in db.execute("SELECT message_json FROM audit_events ORDER BY seq")]
    out = NS(tmp=tmp, op=op, op_id=op_id, cid=cid, chain=chain, every=every, fills=fills,
             audit=audit2.by_correlation(cid), llm_calls=client.calls)
    store.close()
    return out


@pytest.fixture(scope="module")
def cycle(tmp_path_factory):
    return _run_cycle(tmp_path_factory.mktemp("ac"))


def _by_type(c):
    out = {}
    for m in c.chain.messages:
        out.setdefault(m["message_type"], []).append(m)
    return out


def _one(c, mtype):
    (m,) = _by_type(c)[mtype]
    return m


def test_cycle_reaches_order_filled(cycle):
    filled = _one(cycle, "ORDER_FILLED")
    (buy,) = [f for f in cycle.fills if f.side == "BUY"]
    assert filled["payload"]["fill_id"] == buy.fill_id
    assert cycle.op["record"]["human_authorization"]["authorized_by"] == "OWNER"


# ============================================================= TC-AC-03
FILLS = ("ORDER_FILLED", "ORDER_PARTIALLY_FILLED")


def _records(c, event_type, stage=None):
    return [e for e in c.audit if e["event_type"] == event_type and e["inputs"].get("stage") == stage]


def _assert_all_linked(c):
    """«todos los eventos comparten correlation_id; cada evento distinto del primero tiene causation_id
    que apunta a un evento existente del mismo ciclo», sobre mensajes y registros §6 juntos."""
    # nada de esta operación quedó bajo otro correlation_id
    refs = (c.op_id, c.op["record"]["proposal"]["proposal_id"])
    assert [m["message_type"] for m in c.every if m["correlation_id"] != c.cid
            and (m["message_type"] != "STARTUP_RECONCILIATION_COMPLETED" or any(r in json.dumps(m) for r in refs))] == []
    first, *rest = c.chain.messages
    assert first["message_type"] == "ANALYSIS_REQUESTED" and first["causation_id"] is None
    ids = {m["message_id"] for m in c.chain.messages} | {e["audit_event_id"] for e in c.audit}
    for item in rest + c.audit:
        name = item.get("message_type") or item["event_type"]
        own = item.get("message_id") or item["audit_event_id"]
        assert item["correlation_id"] == c.cid, name
        assert item["causation_id"] in ids - {own}, (name, item["causation_id"])
    for m in c.chain.messages:
        validate_message(m)


def test_tc_ac_03_correlation_and_causation(cycle):
    """«Input: ciclo completo hasta ORDER_FILLED (Paper Trading). Expected: todos los eventos comparten
    `correlation_id`; cada evento distinto del primero tiene `causation_id` que apunta a un evento
    existente del mismo ciclo.»

    Alcance: mensajes del contrato universal y registros §6 con el `correlation_id` del ciclo. Los registros
    de estado de riesgo (`risk-state-<mes>`) y de apertura de la cuenta Paper no pertenecen a un ciclo."""
    _assert_all_linked(cycle)


def test_tc_ac_03_parents_follow_data_flow(cycle):
    """data_flow.md §5: E1..E15, «cada `causation_id` apunta al evento que causa el siguiente»."""
    mid = lambda t: _one(cycle, t)["message_id"]                      # noqa: E731
    cause = lambda t: _one(cycle, t)["causation_id"]                  # noqa: E731
    (human,) = _records(cycle, "HUMAN_AUTHORIZATION")
    assert cause("ANALYSIS_REQUESTED") is None                                        # E1
    for child, parent in (
            ("REGIME_CLASSIFIED", "ANALYSIS_REQUESTED"),                              # E2←E1
            ("ML_INFERENCE_COMPLETED", "ANALYSIS_REQUESTED"),                         # E3←E1
            ("STRATEGY_CANDIDATE", "REGIME_CLASSIFIED"),                              # E4←E2
            ("MARKET_ANALYSIS_COMPLETED", "STRATEGY_CANDIDATE"),                      # E5←E4
            ("MACRO_ANALYSIS_COMPLETED", "STRATEGY_CANDIDATE"),                       # E6←E4
            ("STRATEGY_ANALYSIS_COMPLETED", "STRATEGY_CANDIDATE"),                    # E7←E4
            ("DECISION_SYNTHESIS_COMPLETED", "MARKET_ANALYSIS_COMPLETED"),            # E8←E5 (principal)
            ("TRADE_PROPOSAL", "DECISION_SYNTHESIS_COMPLETED"),                       # E9←E8
            ("RISK_APPROVED", "TRADE_PROPOSAL"),                                      # E10←E9
            ("RISK_ANALYSIS_COMPLETED", "RISK_APPROVED"),                             # E11←E10
            ("ORDER_FILLED", "ORDER_SUBMITTED"),                                      # E14←E13
            ("STOP_ORDER_PLACED", "ORDER_FILLED")):                                   # E15←E14
        assert cause(child) == mid(parent), (child, parent)
    assert human["causation_id"] == mid("RISK_APPROVED")                              # E12←E10
    assert cause("ORDER_SUBMITTED") == human["audit_event_id"]                        # E13←E12
    # E12 solo existe como registro §6: la cadena de mensajes por sí sola lo ve como huérfano
    assert cycle.chain.orphans == [mid("ORDER_SUBMITTED")]
    # sin padre propio en data_flow: cuelgan del TRADE_PROPOSAL
    for m in _by_type(cycle)["OPERATION_STATE_CHANGED"]:
        assert m["causation_id"] == mid("TRADE_PROPOSAL")
    # registros §6: el Risk Manager encadena desde E9; la puerta sigue a la autorización
    evaluation = [e for e in cycle.audit if e["event_type"] != "HUMAN_AUTHORIZATION"
                  and e["inputs"].get("stage") is None]
    assert evaluation[0]["causation_id"] == mid("TRADE_PROPOSAL")
    assert [e["causation_id"] for e in evaluation[1:]] == [e["audit_event_id"] for e in evaluation[:-1]]
    (gate,) = _records(cycle, "TRADE_VALIDATION", "EXECUTION_GATE")
    assert gate["causation_id"] == human["audit_event_id"]


def test_tc_ac_03_reduced_quantity_and_post_fill_records(tmp_path):
    """Registros §6 del motor de entrada: la reducción al enviar sigue a E12; la POST_FILL, a E14."""
    c = _run_cycle(tmp_path, price="55200", after=lambda rt, sources, op_id: rt.entry._audit(
        op_id, "TRADE_VALIDATION", "POST_FILL", "BLOCKED", "prueba", {}, {}))
    _assert_all_linked(c)
    (human,) = _records(c, "HUMAN_AUTHORIZATION")
    (reduction,) = _records(c, "POSITION_SIZING", "EXECUTION_REDUCTION")
    (post,) = _records(c, "TRADE_VALIDATION", "POST_FILL")
    assert reduction["causation_id"] == human["audit_event_id"]
    assert post["causation_id"] == _one(c, "ORDER_FILLED")["message_id"]


def _stop_executes(rt, sources, op_id):
    sources.candles = [MinuteCandle(NOW + timedelta(minutes=1), D("54100"), D("54150"), D("53900"), D("53950"))]
    sources.now, sources.price = NOW + timedelta(minutes=3), D("53950")
    rt.run_once()


def _voluntary_exit(rt, sources, op_id):
    rt.protection.sell_position(op_id, "salida de prueba")


@pytest.mark.parametrize("exit_path, submission", [(_stop_executes, "STOP_ORDER_PLACED"),
                                                   (_voluntary_exit, "ORDER_SUBMITTED")])
def test_tc_ac_03_exit_fill_hangs_from_its_submission(tmp_path, exit_path, submission):
    """Salidas: la ejecución de venta cuelga del evento que envió esa orden."""
    c = _run_cycle(tmp_path, after=exit_path)
    _assert_all_linked(c)
    (sale,) = [m for m in _by_type(c)["ORDER_FILLED"] if m["payload"].get("side") == "SELL"]
    (sent,) = [m for m in _by_type(c)[submission]
               if m["payload"]["client_order_id"] == sale["payload"]["client_order_id"]]
    assert sale["causation_id"] == sent["message_id"]
    if exit_path is _voluntary_exit:      # data_flow no fija el padre de la venta: sigue el TRADE_PROPOSAL
        assert sent["causation_id"] == _one(c, "TRADE_PROPOSAL")["message_id"]


def test_tc_ac_03_failing_causal_lookup_does_not_change_the_operation(tmp_path, monkeypatch):
    """La consulta causal es solo trazabilidad: si falla, la puerta decide igual, la orden se envía, la
    causa queda nula y nada aborta. La lectura de integridad de la puerta (fail-closed) no se toca."""
    real, failed = RiskAuditStore.by_operation, []

    def by_operation(store, operation_id):
        if sys._getframe(1).f_code.co_name == "authorization_event_id":
            failed.append(operation_id)
            raise sqlite3.OperationalError("fallo inyectado")
        return real(store, operation_id)

    monkeypatch.setattr(RiskAuditStore, "by_operation", by_operation)
    c = _run_cycle(tmp_path)                       # exige además `not rt.degraded`
    assert failed
    (gate,) = _records(c, "TRADE_VALIDATION", "EXECUTION_GATE")
    assert gate["decision"] == "APPROVED" and gate["causation_id"] is None
    assert _one(c, "ORDER_FILLED") and c.op["state"] == "POSITION_OPEN"
    # el mensaje enviado conserva el respaldo registrado
    assert _one(c, "ORDER_SUBMITTED")["causation_id"] == _one(c, "TRADE_PROPOSAL")["message_id"]


# ============================================================= TC-AC-04
def test_tc_ac_04_historical_reconstruction(cycle):
    """«Input: `correlation_id` de un ciclo terminado. Expected: con los registros se reconstruyen datos
    usados, análisis de cada agente (modelo, prompt, versión), propuesta, decisión del Risk Manager,
    autorización, órdenes y resultado; los registros no se alteran (TC-SEC-004).»"""
    # datos usados
    ctx = _one(cycle, "ANALYSIS_REQUESTED")["payload"]["market_context"]
    assert all(ctx["ohlcv"][tf] for tf in ("D1", "H4", "H1"))
    # análisis de cada agente (modelo, prompt, versión)
    analyses = {m["payload"]["agent"]: m["payload"] for m in cycle.chain.messages if "agent" in m["payload"]}
    assert set(analyses) == set(LLM_AGENTS)
    for agent, a in analyses.items():
        assert a["model_id"] and a["prompt_version"] and a["schema_version"], agent
        assert a["status"] == "COMPLETED", agent
    # propuesta y decisión del Risk Manager
    proposal = _one(cycle, "TRADE_PROPOSAL")["payload"]
    risk = _one(cycle, "RISK_APPROVED")["payload"]
    assert risk["proposal_id"] == proposal["proposal_id"] and risk["result"] == "RISK_APPROVED"
    (decision,) = [e for e in cycle.audit if e["event_type"] == "TRADE_VALIDATION"
                   and e["result"].get("result") == "RISK_APPROVED"]
    assert decision["operation_id"] == cycle.op_id
    # autorización
    (human,) = [e for e in cycle.audit if e["event_type"] == "HUMAN_AUTHORIZATION"]
    ha = human["result"]["human_authorization"]
    assert human["decision"] == "APPROVED" and human["operation_id"] == cycle.op_id
    assert ha["risk_authorization_id"] == risk["authorization_id"]
    # órdenes
    submitted = [m["payload"] for m in _by_type(cycle)["ORDER_SUBMITTED"]]
    filled = _one(cycle, "ORDER_FILLED")["payload"]
    assert filled["client_order_id"] in {s["client_order_id"] for s in submitted}
    assert _by_type(cycle)["STOP_ORDER_PLACED"]
    states = [m["payload"]["new_state"] for m in _by_type(cycle)["OPERATION_STATE_CHANGED"]]
    assert states == ["RISK_APPROVED", "AWAITING_AUTH", "AUTHORIZED", "ENTRY_PENDING", "ENTRY_FILLED",
                      "POSITION_OPEN"]
    # resultado
    (buy,) = [f for f in cycle.fills if f.side == "BUY"]
    assert (D(filled["quantity"]), D(filled["price"]), D(filled["fee_usdt"])) == (
        buy.quantity, buy.price, buy.fee_usdt)
    assert filled["operation_id"] == cycle.op_id and cycle.op["state"] == states[-1]


def test_tc_ac_04_records_cannot_be_altered(cycle):
    """«los registros no se alteran (TC-SEC-004)»: UPDATE y DELETE rechazados en ambos almacenes."""
    for name, table, column in (("messages.db", "audit_events", "correlation_id"),
                                ("audit.db", "risk_audit_events", "correlation_id")):
        db = sqlite3.connect(cycle.tmp / name)
        try:
            for sql in (f"UPDATE {table} SET {column}='x'", f"DELETE FROM {table}"):
                with pytest.raises(sqlite3.DatabaseError):
                    db.execute(sql)
        finally:
            db.close()


# ============================================================= TC-AC-15
def test_tc_ac_15_versions_recoverable_from_order_filled(cycle):
    """«Procedimiento: revisar un registro de ORDER_FILLED con su `correlation_id`. Expected: contiene las
    versiones de prompt, modelo LLM, estrategia, contratos JSON y reglas de riesgo.»

    Lectura aplicada: el registro del ciclo localizado por el `correlation_id` de ORDER_FILLED (el payload
    de ORDER_FILLED por sí solo no lleva las versiones)."""
    assert _one(cycle, "ORDER_FILLED")["correlation_id"] == cycle.cid
    analyses = {m["payload"]["agent"]: m["payload"] for m in cycle.chain.messages if "agent" in m["payload"]}
    # prompt y modelo LLM de cada agente invocado
    assert {c[0] for c in cycle.llm_calls} == set(analyses) == set(LLM_AGENTS)
    for agent, a in analyses.items():
        assert a["prompt_version"] == PROMPTS[agent].version, agent
        assert a["model_id"] == AGENT_MODELS[agent], agent
    # estrategia
    for mtype in ("STRATEGY_CANDIDATE", "TRADE_PROPOSAL"):
        p = _one(cycle, mtype)["payload"]
        assert (p["strategy_id"], p["strategy_version"]) == ("S1", "1.0.0"), mtype
    # contratos JSON: sobre de cada mensaje, salidas de agentes, propuesta y decisión de riesgo
    assert all(m["schema_version"] for m in cycle.chain.messages)
    assert all(a["schema_version"] for a in analyses.values())
    assert _one(cycle, "TRADE_PROPOSAL")["payload"]["schema_version"]
    # reglas de riesgo
    risk = _one(cycle, "RISK_APPROVED")["payload"]
    assert risk["schema_version"] and risk["risk_rules_version"] == RISK_RULES_VERSION
