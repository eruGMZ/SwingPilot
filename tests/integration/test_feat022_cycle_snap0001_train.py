"""Ciclo E1..E9 sobre velas reales de SNAP-0001, SOLO Train (QA de cierre §3 d.4; DEC-035 paso 3).

Agentes LLM de fixture (RoutingClient), cero red (sockets bloqueados). Estrategia: el piloto TF H4 (RESEARCH,
configuración A; DEC-031) sobre velas reales: sin estrategia ficticia. Se salta si los datos de la snapshot no
están en `var/snapshots` (fuera de Git).
"""
import socket
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "tests" / "unit"))
sys.path.insert(0, str(ROOT / "src"))

import snap0001_train as S  # noqa: E402
from test_engines import synth_from_candidate  # noqa: E402
from test_orchestrator import RoutingClient, orch  # noqa: E402

from swingpilot.audit import EventStore  # noqa: E402
from swingpilot.engines import DecisionCycle, MLEngine, RegimeEngine, StrategyEngine  # noqa: E402
from swingpilot.engines.schemas import validate_engine_payload  # noqa: E402
from swingpilot.ml import ModelRegistry  # noqa: E402
from swingpilot.research.experiments import ExperimentRegistry  # noqa: E402
from swingpilot.research.snapshot import load_manifest_with_sha  # noqa: E402
from swingpilot.research.tf_h4 import TrendFollowingH4Strategy, build_config  # noqa: E402

pytestmark = pytest.mark.skipif(not S.available(), reason="datos de SNAP-0001 no disponibles en var/snapshots")
START_2023 = 1672531200000
N_BARS = 250
E1_E9 = ["ANALYSIS_REQUESTED", "REGIME_CLASSIFIED", "ML_INFERENCE_COMPLETED", "STRATEGY_CANDIDATE",
         "MARKET_ANALYSIS_COMPLETED", "MACRO_ANALYSIS_COMPLETED", "STRATEGY_ANALYSIS_COMPLETED",
         "DECISION_SYNTHESIS_COMPLETED", "TRADE_PROPOSAL"]


@pytest.fixture(scope="module")
def train(tmp_path_factory):
    frames, sha, train_end = S.load_train(tmp_path_factory.mktemp("acc") / "access.jsonl")
    strat = TrendFollowingH4Strategy(build_config("A"))
    found = {}
    for t in S.h4_closes(frames, train_end, START_2023):
        mk = S.market_at(frames, t, N_BARS, sha)
        if mk is None:
            continue
        key = "signal" if strat.evaluate_entry(mk, None, None).proposal is not None else "none"
        found.setdefault(key, mk)
        if len(found) == 2:
            break
    assert set(found) == {"signal", "none"}, "ninguna ventana real de Train con/sin señal"
    return found, sha, train_end


@pytest.fixture
def no_network(monkeypatch):
    attempts = []

    def deny(*a, **k):
        attempts.append(a)
        raise AssertionError("red no permitida")
    monkeypatch.setattr(socket.socket, "connect", deny)
    monkeypatch.setattr(socket, "create_connection", deny)
    yield attempts
    assert attempts == []


def _cycle(tmp_path):
    store = EventStore(tmp_path / "audit.db")
    exps = ExperimentRegistry(tmp_path / "r.jsonl", tmp_path)
    client = RoutingClient(decision_synthesis=synth_from_candidate)
    cyc = DecisionCycle(RegimeEngine(), MLEngine(ModelRegistry(tmp_path / "m.db", exps)),
                        StrategyEngine([TrendFollowingH4Strategy(build_config("A"))]), orch(client, store), store,
                        bars_per_timeframe=100)
    return cyc, client, store


def _check_chain(rep, store, mk, sha, train_end):
    chain = store.get_chain(rep.correlation_id)
    assert chain.complete and len(chain.messages) == len(rep.events)
    ids = {m["message_id"] for m in rep.events}
    e1 = rep.events[0]
    assert e1["causation_id"] is None or e1["causation_id"] not in ids
    for m in rep.events:
        assert m["correlation_id"] == rep.correlation_id
        if m is not e1:
            assert m["causation_id"] in ids                      # causalidad dentro del ciclo
    assert rep.events[1]["causation_id"] == e1["message_id"] and rep.events[2]["causation_id"] == e1["message_id"]
    refs = [r for m in rep.events if "data_refs" in m["payload"] for r in m["payload"]["data_refs"].values()]
    assert refs and all(r["snapshot_id"] == "SNAP-0001" and r["source"] == "snapshot" for r in refs)
    for m in rep.events:
        if "data_refs" in m["payload"]:
            validate_engine_payload(m["message_type"], m["payload"])   # B.0 sin cambios
    _, real_sha = load_manifest_with_sha(S.MANIFEST)
    assert rep.snapshot_binding == {"correlation_id": rep.correlation_id, "snapshot_id": "SNAP-0001",
                                    "manifest_sha256": real_sha} and real_sha == sha
    assert all(c.open_time < train_end for tf in S.TFS for c in mk.bars(tf))


def test_no_setup_on_real_train_candles_makes_zero_llm_calls(tmp_path, train, no_network):
    found, sha, train_end = train
    cyc, client, store = _cycle(tmp_path)
    rep = cyc.run(found["none"], mode="RESEARCH")
    assert rep.outcome == "NO_SETUP" and client.calls == [] and rep.llm_calls == 0
    assert rep.types() == E1_E9[:3] + ["NO_SETUP"]
    _check_chain(rep, store, found["none"], sha, train_end)


def test_candidate_on_real_train_candles_reaches_synthesis_and_e9(tmp_path, train, no_network):
    found, sha, train_end = train
    mk = found["signal"]
    cyc, client, store = _cycle(tmp_path)
    rep = cyc.run(mk, mode="RESEARCH")
    assert rep.outcome == "PROPOSAL_EMITTED" and rep.llm_calls == 4 and len(client.calls) == 4
    assert rep.types() == E1_E9
    cand, synth, prop = rep.events[3], rep.events[7], rep.events[8]
    assert cand["payload"]["strategy_id"] == "TF_H4_A" and cand["payload"]["strategy_status"] == "RESEARCH"
    assert prop["causation_id"] == synth["message_id"]
    assert prop["payload"]["strategy_id"] == "TF_H4_A"
    market_ctx = next(c[2]["context"] for c in client.calls if c[0] == "market_analyst")
    assert all(len(market_ctx["ohlcv"][tf]) == 100 for tf in ("D1", "H4", "H1"))
    _check_chain(rep, store, mk, sha, train_end)
