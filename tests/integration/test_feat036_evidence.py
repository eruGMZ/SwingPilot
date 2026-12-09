"""FEAT-036 PARTE B — AC-036-2: StrategyEngine REAL + EvidenceProvider REAL (archivos de evidencia en tmp, sin red)
cableados por `build_paper_runtime(evidence_provider=...)`. La evidencia es la genuina de las pruebas de B9
(snapshot sintética inyectada, registro de experimentos y aprobación en tmp); reloj, mercado y Telegram son dobles."""
import sys
from datetime import datetime, timezone
from decimal import Decimal as D
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests" / "unit"))
sys.path.insert(0, str(ROOT / "tests" / "integration"))

from swingpilot.ai import AIOrchestrator  # noqa: E402
from swingpilot.ai.provider import AIProviderAdapter  # noqa: E402
from swingpilot.audit import EventStore  # noqa: E402
from swingpilot.audit.event_store import RiskAuditStore  # noqa: E402
from swingpilot.engines import paper_runner as R  # noqa: E402
from swingpilot.engines.cycle import DecisionCycle  # noqa: E402
from swingpilot.engines.ml import MLEngine  # noqa: E402
from swingpilot.engines.regime import RegimeEngine  # noqa: E402
from swingpilot.engines.strategy import StrategyEngine  # noqa: E402
from swingpilot.paper.market import Filters, Quote  # noqa: E402

from test_engines import FakeStrategy, market, e1, regs  # noqa: E402,F401
from test_cr025_b9_3_et10_resolver import approved, gdev, ggrant, grant, make_genuine, _GENUINE, GSID  # noqa: E402,F401
from test_cr023_b7_e2e_window import frozen_statistics  # noqa: E402,F401  (autouse: estadísticos sintéticos)
from tape import favorable_tape  # noqa: E402,F401
from test_cr023_b6_context_reading import EID  # noqa: E402
from test_feat028_cycle import RISK_ANALYST_BODY, RoutingClient  # noqa: E402

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)


class _Sources:
    def price_btc_usdt(self): return Quote(D("55000"), NOW)
    def fx_usdt_mxn(self): return Quote(D("20"), NOW)
    def fx_usdt_mxn_at(self, when): return Quote(D("20"), NOW)
    def instrument_filters(self): return Filters(D("0.00001"), D("0.00001"), D("5"), NOW)
    def closed_candles(self, since): return []


class _Tr:
    sent = []
    def get_updates(self): return []
    def send_message(self, chat, text, buttons=None): return "1"
    def disable_buttons(self, chat, ref): pass


def _build(tmp, regs, provider):
    """Runtime Paper con un DecisionCycle de motores REALES; la estrategia (no fixture) apunta al experimento genuino."""
    messages = EventStore(tmp / "messages.db")
    strat = FakeStrategy()
    strat.experiment_ref = EID
    orch = AIOrchestrator(AIProviderAdapter(RoutingClient(risk_analyst=RISK_ANALYST_BODY), sleep=lambda s: None),
                          messages)
    cycle = DecisionCycle(RegimeEngine(None), MLEngine(regs[1]), StrategyEngine([strat]), orch, messages,
                          bars_per_timeframe=30)
    kw = {} if provider is None else {"evidence_provider": provider}
    return R.build_paper_runtime(
        data_dir=tmp / "data", owner_id="owner-36", chat_id="c1", clock=lambda: NOW, sources=_Sources(),
        transport=_Tr(), audit_store=RiskAuditStore(tmp / "audit.db"), message_store=messages,
        orchestrator=orch, decision_cycle=cycle, **kw)


def _strategy_step(rt):
    mk = market()
    req = e1(mk)
    regime, _ = rt.production._cycle.regime.run(req, mk)
    ml = rt.production._cycle.ml.run(req, mk)
    return rt.production._cycle.strategy.run(regime, ml, mk, mode="PAPER")[-1]


def test_real_strategy_engine_with_real_evidence_provider_is_eligible(regs, tmp_path, gdev):
    (tmp_path / "ev").mkdir()
    (tmp_path / "rt").mkdir()
    reg, store, c, selp, prov = approved(tmp_path / "ev", gdev)        # registro, aprobación y selección en tmp
    rt = _build(tmp_path / "rt", regs, prov)
    try:
        assert rt.production._cycle.strategy.evidence_provider is prov            # cableado por build_paper_runtime
        msg = _strategy_step(rt)
        assert msg["message_type"] == "STRATEGY_CANDIDATE" and msg["payload"]["result_status"] == "COMPLETED", msg
    finally:
        rt.close()


def test_real_strategy_engine_without_evidence_provider_is_undeterminable(regs, tmp_path):
    (tmp_path / "rt").mkdir()
    rt = _build(tmp_path / "rt", regs, None)
    try:
        assert rt.production._cycle.strategy.evidence_provider is None
        msg = _strategy_step(rt)
        assert msg["status"] == "FAILED" and msg["payload"]["error"]["code"] == "ELIGIBILITY_UNDETERMINED"
    finally:
        rt.close()
