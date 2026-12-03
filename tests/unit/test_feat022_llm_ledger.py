"""FEAT-022 AC-022-6 (DEC-035 §2 y anexo): libro de corridas reales con LLM. Solo transporte sintético:
ninguna prueba construye un cliente real ni abre conexiones."""
import json
import socket
from datetime import datetime, timedelta, timezone
import sqlite3
import sys
import threading
from pathlib import Path
from types import SimpleNamespace as NS

import anthropic
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_engines import FakeStrategy, _et10_not_under_test, market, regs, synth_from_candidate  # noqa: E402,F401
from test_orchestrator import REQ, RoutingClient  # noqa: E402

from swingpilot.ai import AIProviderAdapter  # noqa: E402
from swingpilot.ai import ledger as L  # noqa: E402
from swingpilot.ai.budget import MONTHLY_CAP_USD, AIBudget, call_cost_usd  # noqa: E402
from swingpilot.ai.provider import AGENT_MODELS, MAX_TOKENS  # noqa: E402
from swingpilot.audit import EventStore  # noqa: E402
from swingpilot.engines import MLEngine, RegimeEngine, StrategyEngine  # noqa: E402
from swingpilot.engines.cycle import run_ledger_gated_cycle  # noqa: E402


# --------------------------------------------------------------------------------------- utilidades
@pytest.fixture
def decisions(tmp_path):
    d = tmp_path / "decisions"
    d.mkdir()
    (d / "DEC-999_prueba.md").write_text("texto\nAUTORIZA: CORRIDA-LLM R1\nAUTORIZA: CORRIDA-LLM R2\n"
                                         "AUTORIZA: CORRIDA-LLM R3\nAUTORIZA: CORRIDA-LLM R4\n"
                                         "no AUTORIZA: CORRIDA-LLM R9\n" +
                                         "".join(f"AUTORIZA: CORRIDA-LLM T{i}\n" for i in range(20)))
    return d


@pytest.fixture
def budget(tmp_path):
    b = AIBudget(tmp_path / "budget.db")
    yield b
    b.close()


@pytest.fixture
def ledger(tmp_path):
    lg = L.LLMRunLedger(tmp_path / "ledger.db")
    yield lg
    lg.close()


def spend(lg, monthly, decisions, run_ref, usd, cycle_id=None):
    """Gasto previo sintético: reserva, liquida exactamente `usd` y cierra."""
    lg.consume_authorization(run_ref, decisions)
    res = lg.reserve_cycle(cycle_id or f"c-{run_ref}", run_ref, usd, monthly)
    lg._record_call(res.cycle_id, run_ref, "market_analyst", "claude-haiku-5-5", 0, 0, L.to_nano(usd), False)
    res.used_nano = L.to_nano(usd)
    res.close()


def gated(tmp_path, regs, client, lg, monthly, decisions, run_ref="R1", strategies=None, factory=None, **kw):
    store = EventStore(tmp_path / f"audit-{len(list(tmp_path.glob('audit-*.db')))}.db")
    return run_ledger_gated_cycle(
        run_ref=run_ref, ledger=lg, monthly_budget=monthly, client_factory=factory or (lambda: client),
        regime=RegimeEngine(), ml=MLEngine(regs[1]),
        strategy=StrategyEngine(strategies if strategies is not None else [FakeStrategy(status="RESEARCH")]),
        store=store, market=market(), mode="RESEARCH", bars_per_timeframe=30, decisions_dir=decisions, **kw)


def truncated(agent):
    return NS(stop_reason="max_tokens", stop_details=None, model=AGENT_MODELS[agent],
              content=[NS(type="text", text='{"status": "COMPL')], usage=NS(input_tokens=1000, output_tokens=8000))


# --------------------------------------------------------------------------------------- peor caso
def test_worst_case_cycle_fits_under_cap_with_gated_output_limit(tmp_path, regs, ledger, budget, decisions):
    client = RoutingClient(decision_synthesis=synth_from_candidate)
    rep = gated(tmp_path, regs, client, ledger, budget, decisions)
    wc = rep.ledger["worst_case_usd"]
    assert 0 < wc <= L.LEDGER_CAP_USD
    assert rep.ledger["reserved_usd"] == pytest.approx(wc, abs=1e-9)
    # la parte fija (sin contexto) con 8000: Fase 3 ×3 ×2 + síntesis (3 salidas de 8000 en la entrada) ×2
    floor = sum(2 * call_cost_usd(AGENT_MODELS[a], L._fixed_tokens(a), 8000) for a in L.PHASE3) + 2 * call_cost_usd(
        AGENT_MODELS["decision_synthesis"], L._fixed_tokens("decision_synthesis") + 3 * 8000, 8000)
    assert floor < wc
    # con 16000 (sin el tope de corridas controladas) el mismo ciclo no cabría (DEC-035 anexo)
    assert floor < L.LEDGER_CAP_USD < 2 * call_cost_usd("claude-sonnet-5-5", L._fixed_tokens("decision_synthesis")
                                                       + 3 * 16000, 16000) + 0.05


def test_worst_case_counts_one_retry_per_call():
    req = {"payload": {"market_context": {}, "macro_context": {}}}
    one = L.worst_case_cycle_usd(req, [], max_tokens=8000)
    ctx = L._bytes(req["payload"]) + L._bytes([]) + L.ENVELOPE_MARGIN_BYTES
    single = sum(call_cost_usd(AGENT_MODELS[a], L._fixed_tokens(a) + ctx, 8000) for a in L.PHASE3) + call_cost_usd(
        AGENT_MODELS["decision_synthesis"], L._fixed_tokens("decision_synthesis") + L._bytes([]) + L.ENVELOPE_MARGIN_BYTES
        + 3 * (10000 + L.ENVELOPE_MARGIN_BYTES), 8000)           # 8000 × 1.25 por salida de la Fase 3 (F1)
    assert one == pytest.approx(2 * single)


# --------------------------------------------------------------------------------------- umbrales 0.40 / 0.50
def test_warning_at_040_once_on_committed_including_open_reservations(tmp_path, budget, decisions):
    seen = []
    lg = L.LLMRunLedger(tmp_path / "w.db", on_warning=seen.append)
    spend(lg, budget, decisions, "R1", 0.30)
    lg.consume_authorization("R2", decisions)
    r = lg.reserve_cycle("c2", "R2", 0.0999, budget)           # 0.3999 comprometido: sin aviso
    assert seen == [] and not lg.warning_sent()
    r.close()                                                     # nada usado → se libera
    lg.consume_authorization("R3", decisions)
    lg.reserve_cycle("c3", "R3", 0.10, budget)                    # 0.40 con la reserva ABIERTA: aviso
    assert seen == [pytest.approx(0.40)] and lg.warning_sent()
    lg.consume_authorization("R4", decisions)
    lg.reserve_cycle("c4", "R4", 0.05, budget)                    # una sola vez
    assert len(seen) == 1


def test_block_at_050_and_reservation_crossing_it_is_refused(ledger, budget, decisions):
    spend(ledger, budget, decisions, "R1", 0.40)
    ledger.consume_authorization("R2", decisions)
    with pytest.raises(L.LedgerRefused) as e:
        ledger.reserve_cycle("c2", "R2", 0.100000001, budget)    # cruzaría 0.50
    assert e.value.code == "AI_LEDGER_CAP_REACHED"
    assert ledger.committed_usd() == pytest.approx(0.40)         # nada escrito
    r = ledger.reserve_cycle("c2", "R2", 0.10, budget)            # exactamente 0.50: cabe
    assert ledger.committed_usd() == pytest.approx(0.50)
    ledger.consume_authorization("R3", decisions)
    with pytest.raises(L.LedgerRefused, match="AI_LEDGER_CAP_REACHED"):
        ledger.reserve_cycle("c3", "R3", 0.000001, budget)        # bloqueado a 0.50 (con reserva abierta)
    r.close()
    assert ledger.committed_usd() == pytest.approx(0.40)         # lo no usado se libera


def test_cap_is_cumulative_over_ledger_life_not_per_run(ledger, budget, decisions):
    for i in range(5):
        spend(ledger, budget, decisions, f"T{i}", 0.10)
    ledger.consume_authorization("T5", decisions)
    with pytest.raises(L.LedgerRefused, match="AI_LEDGER_CAP_REACHED"):
        ledger.reserve_cycle("c", "T5", 0.01, budget)


def test_gated_cycle_blocked_by_ledger_makes_zero_calls(tmp_path, regs, ledger, budget, decisions):
    spend(ledger, budget, decisions, "R2", 0.45)
    client = RoutingClient(decision_synthesis=synth_from_candidate)
    rep = gated(tmp_path, regs, client, ledger, budget, decisions)
    assert rep.outcome == "AI_BLOCKED" and client.calls == [] and rep.llm_calls == 0
    assert rep.ledger["refused"] == "AI_LEDGER_CAP_REACHED" and "TRADE_PROPOSAL" not in rep.types()
    assert ledger.committed_usd() == pytest.approx(0.45)


# --------------------------------------------------------------------------------------- atomicidad
def test_concurrent_reservations_are_atomic_across_connections(tmp_path, budget, decisions):
    path = tmp_path / "conc.db"
    setup = L.LLMRunLedger(path)
    for i in range(12):
        setup.consume_authorization(f"T{i}", decisions)
    setup.close()
    results, barrier = [], threading.Barrier(12)

    def worker(i):
        lg = L.LLMRunLedger(path)                                 # conexión propia (como otro proceso)
        barrier.wait()
        try:
            lg.reserve_cycle(f"c{i}", f"T{i}", 0.09, budget)
            results.append("ok")
        except L.LedgerRefused as e:
            results.append(e.code)
        finally:
            lg.close()
    ts = [threading.Thread(target=worker, args=(i,)) for i in range(12)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert results.count("ok") == 5                               # 5 × 0.09 = 0.45; la 6.ª cruzaría 0.50
    assert results.count("AI_LEDGER_CAP_REACHED") == 7
    check = L.LLMRunLedger(path)
    assert check.committed_usd() == pytest.approx(0.45) and check.committed_usd() <= L.LEDGER_CAP_USD
    check.close()


# --------------------------------------------------------------------------------------- reintentos y pool del ciclo
def test_retry_per_call_is_covered_and_spend_stays_within_reservation(tmp_path, regs, ledger, budget, decisions):
    err = anthropic.APIConnectionError(request=REQ)
    client = RoutingClient(market_analyst=[err, None], macro_analyst=[err, None], strategy_analyst=[err, None],
                           decision_synthesis=[err, synth_from_candidate])
    rep = gated(tmp_path, regs, client, ledger, budget, decisions)
    assert rep.outcome == "PROPOSAL_EMITTED"
    assert len(client.calls) == 8                                 # 4 agentes × (1 + 1 reintento)
    assert 0 < rep.ledger["used_usd"] <= rep.ledger["reserved_usd"]
    calls = [e for e in ledger.events() if e["kind"] == "CALL"]
    assert len(calls) == 8                                        # F5: error de conexión → CALL a su estimación
    assert sum(e["estimated"] for e in calls) == 4
    assert ledger.committed_usd() == pytest.approx(ledger.settled_usd())   # reserva cerrada
    assert budget.spent_this_month() == pytest.approx(ledger.settled_usd(), abs=1e-6)


def test_call_that_does_not_fit_remaining_cycle_reservation_is_not_sent(ledger, budget, decisions):
    ledger.consume_authorization("R1", decisions)
    res = ledger.reserve_cycle("c1", "R1", 0.01, budget)
    assert res.try_reserve("claude-sonnet-5-5", 1000, 8000) is None     # 0.082 > 0.01: no se envía
    rid = res.try_reserve("claude-haiku-5-5", 1000, 8000)               # 0.0041 cabe
    assert rid is not None
    assert res.try_reserve("claude-haiku-5-5", 1000, 8000) is not None
    assert res.try_reserve("claude-haiku-5-5", 1000, 8000) is None      # en vuelo 0.0082 + 0.0041 > 0.01


# --------------------------------------------------------------------------------------- tope mensual
def test_monthly_headroom_checked_at_cycle_reservation(ledger, budget, decisions):
    budget.record("decision_synthesis", "claude-sonnet-5-5", 0, 480_000)   # 4.80 USD del mes
    assert budget.monthly_headroom_usd() == pytest.approx(MONTHLY_CAP_USD - 4.80)
    ledger.consume_authorization("R1", decisions)
    with pytest.raises(L.LedgerRefused) as e:
        ledger.reserve_cycle("c1", "R1", 0.25, budget)
    assert e.value.code == "AI_MONTHLY_HEADROOM_INSUFFICIENT" and ledger.committed_usd() == 0
    ledger.reserve_cycle("c1", "R1", 0.20, budget)                 # justo el margen


def test_monthly_per_call_cap_still_applies_inside_cycle(ledger, budget, decisions):
    ledger.consume_authorization("R1", decisions)
    res = ledger.reserve_cycle("c1", "R1", 0.10, budget)
    budget.record("decision_synthesis", "claude-sonnet-5-5", 0, 500_000)   # otro consumidor agota el mes (5.00)
    assert res.try_reserve("claude-haiku-5-5", 1000, 8000) is None


def test_ledger_requires_monthly_budget(ledger, decisions):
    ledger.consume_authorization("R1", decisions)
    with pytest.raises(L.LedgerRefused, match="AI_BUDGET_REQUIRED"):
        ledger.reserve_cycle("c1", "R1", 0.01, None)


# --------------------------------------------------------------------------------------- persistencia
def test_persistence_across_restart_open_reservation_stays_committed(tmp_path, budget, decisions):
    path = tmp_path / "p.db"
    lg = L.LLMRunLedger(path)
    spend(lg, budget, decisions, "R1", 0.12)
    lg.consume_authorization("R2", decisions)
    lg.reserve_cycle("c2", "R2", 0.20, budget)                    # el proceso «cae» sin cerrar
    lg.close()
    lg2 = L.LLMRunLedger(path)
    assert lg2.committed_usd() == pytest.approx(0.32) and lg2.settled_usd() == pytest.approx(0.12)
    with pytest.raises(L.LedgerRefused, match="LLM_RUN_ALREADY_USED"):
        lg2.consume_authorization("R1", decisions)                # el consumo también persiste
    lg2.close()


def test_ledger_is_append_only(ledger, budget, decisions):
    spend(ledger, budget, decisions, "R1", 0.01)
    for sql in ("UPDATE llm_ledger SET amount_nano=0", "DELETE FROM llm_ledger",
                "UPDATE llm_runs SET run_ref='x'", "DELETE FROM llm_runs"):
        with pytest.raises(sqlite3.DatabaseError, match="inmutable"):
            ledger._db.execute(sql)
    with pytest.raises(sqlite3.IntegrityError):
        ledger._db.execute("INSERT INTO llm_ledger(at_utc,kind,cycle_id,run_ref,amount_nano) "
                           "VALUES ('t','RESERVE','c-R1','R1',1)")   # una sola reserva por ciclo


# --------------------------------------------------------------------------------------- opt-in y red
def test_unauthorized_run_never_builds_client(tmp_path, regs, ledger, budget, decisions):
    built = []
    for ref in ("R9", "NOPE", "../x", ""):
        with pytest.raises(L.LedgerRefused, match="LLM_RUN_NOT_AUTHORIZED"):
            gated(tmp_path, regs, None, ledger, budget, decisions, run_ref=ref, factory=lambda: built.append(1))
    assert built == [] and ledger.events() == []


def test_each_authorization_is_single_use(tmp_path, regs, ledger, budget, decisions):
    client = RoutingClient(decision_synthesis=synth_from_candidate)
    assert gated(tmp_path, regs, client, ledger, budget, decisions).outcome == "PROPOSAL_EMITTED"
    built = []
    with pytest.raises(L.LedgerRefused, match="LLM_RUN_ALREADY_USED"):
        gated(tmp_path, regs, client, ledger, budget, decisions, factory=lambda: built.append(1))
    assert built == []


def test_reservation_requires_consumed_authorization(ledger, budget):
    with pytest.raises(L.LedgerRefused, match="LLM_RUN_NOT_AUTHORIZED"):
        ledger.reserve_cycle("c", "R1", 0.01, budget)


def test_default_and_gated_paths_make_zero_network_calls(tmp_path, regs, ledger, budget, decisions, monkeypatch):
    attempts = []

    def deny(*a, **k):
        attempts.append(a)
        raise AssertionError("red no permitida en pruebas")
    monkeypatch.setattr(socket.socket, "connect", deny)
    monkeypatch.setattr(socket, "create_connection", deny)
    with pytest.raises(L.LedgerRefused):                          # ruta por defecto: sin autorización
        gated(tmp_path, regs, None, ledger, budget, decisions, run_ref="R9",
              factory=lambda: anthropic.Anthropic(api_key="x", max_retries=0))
    client = RoutingClient(decision_synthesis=synth_from_candidate)   # ruta controlada, transporte sintético
    assert gated(tmp_path, regs, client, ledger, budget, decisions).outcome == "PROPOSAL_EMITTED"
    assert attempts == []


def test_no_setup_run_consumes_authorization_but_reserves_nothing(tmp_path, regs, ledger, budget, decisions):
    client = RoutingClient()
    rep = gated(tmp_path, regs, client, ledger, budget, decisions, strategies=[])
    assert rep.outcome == "NO_SETUP" and client.calls == [] and ledger.committed_usd() == 0
    assert "reserved_usd" not in rep.ledger


# --------------------------------------------------------------------------------------- tope de salida y truncado
def test_8000_output_cap_applies_only_to_gated_runs(tmp_path, regs, ledger, budget, decisions):
    assert MAX_TOKENS == 16000 and AIProviderAdapter(RoutingClient()).max_tokens == 16000
    plain = RoutingClient()
    AIProviderAdapter(plain, sleep=lambda s: None).call_agent(
        "macro_analyst", system="s", user_content='{"agent": "macro_analyst"}', output_schema={"type": "object"})
    assert plain.calls[0][1]["max_tokens"] == 16000
    client = RoutingClient(decision_synthesis=synth_from_candidate)
    gated(tmp_path, regs, client, ledger, budget, decisions)
    assert {c[1]["max_tokens"] for c in client.calls} == {8000}
    assert {c[1]["model"] for c in client.calls} == set(AGENT_MODELS.values()) - {"risk_analyst"} \
        and all(c[1]["output_config"]["effort"] == "medium" for c in client.calls)   # AC-022-7 sin cambios
    for bad in (0, 16001, True, 8000.0):
        with pytest.raises(ValueError):
            AIProviderAdapter(RoutingClient(), max_tokens=bad)


def test_truncated_output_fails_closed_and_cost_is_settled(tmp_path, regs, ledger, budget, decisions):
    client = RoutingClient(decision_synthesis=[truncated("decision_synthesis"), truncated("decision_synthesis")])
    rep = gated(tmp_path, regs, client, ledger, budget, decisions)
    assert rep.outcome == "AI_FAILED" and "TRADE_PROPOSAL" not in rep.types() and rep.normalization is None
    e8 = next(m for m in rep.events if m["message_type"] == "DECISION_SYNTHESIS_COMPLETED")
    assert e8["status"] == "FAILED" and e8["payload"]["error"]["code"] == "OUT_OF_CONTRACT"
    assert "max_tokens" in e8["payload"]["error"]["message"]
    syn = [e for e in ledger.events() if e["kind"] == "CALL" and e["agent"] == "decision_synthesis"]
    assert len(syn) == 2 and all(e["output_tokens"] == 8000 for e in syn)   # ambos intentos liquidados
    assert rep.ledger["used_usd"] <= rep.ledger["reserved_usd"]
    assert ledger.committed_usd() == pytest.approx(ledger.settled_usd())


# --------------------------------------------------------------------------------------- F1: cota en tokens de la síntesis
def _padded(agent, nbytes):
    """Salida válida de la Fase 3 rellenada hasta ~`nbytes`, con usage a 3.5 B/token (reproducción de la QA)."""
    from test_orchestrator import BODIES
    body = dict(BODIES[agent])
    body["sources"] = ["x" * 1000] * (nbytes // 1000)
    text = json.dumps(body)
    return NS(stop_reason="end_turn", stop_details=None, model=AGENT_MODELS[agent], content=[NS(type="text", text=text)],
              usage=NS(input_tokens=20000, output_tokens=min(int(len(text) / 3.5), 8000)))


@pytest.mark.parametrize("nbytes", [20000, 28000])
def test_synthesis_retry_fits_with_three_large_phase3_outputs(tmp_path, regs, ledger, budget, decisions, nbytes):
    """QA de AC-022-6, F1: tres salidas de ~28 KB (≈ 8000 tokens) y una síntesis truncada → el reintento cabe."""
    trunc = NS(stop_reason="max_tokens", stop_details=None, model=AGENT_MODELS["decision_synthesis"],
               content=[NS(type="text", text='{"status": "COMPL')], usage=NS(input_tokens=30000, output_tokens=8000))
    client = RoutingClient(**{a: [_padded(a, nbytes)] for a in L.PHASE3},
                           decision_synthesis=[trunc, synth_from_candidate])
    rep = gated(tmp_path, regs, client, ledger, budget, decisions)
    assert rep.outcome == "PROPOSAL_EMITTED"
    assert client.agents_called().count("decision_synthesis") == 2
    assert 0 < rep.ledger["used_usd"] <= rep.ledger["reserved_usd"] == pytest.approx(rep.ledger["worst_case_usd"])


def test_synthesis_bound_uses_measured_tokens_and_never_exceeds_worst_case_share():
    content = json.dumps({"agent": "decision_synthesis", "context": {"phase2": {"a": "y" * 500},
                         "inputs": {a: {"sources": ["x" * 28000]} for a in L.PHASE3}}})
    b = L.synthesis_input_bound("sys", content, {"type": "object"}, {a: 8000 for a in L.PHASE3})
    static = len("sys") + L._bytes({"type": "object"}) + L.REQUEST_MARGIN_TOKENS
    assert b < L._bytes(content) + static                          # menor que la cota por bytes
    assert b >= 3 * (10000 + L.ENVELOPE_MARGIN_BYTES)               # 8000 × 1.25 + sobre por salida
    # sin una medida o con otra forma: None → el adaptador usa la cota por bytes (nunca se subestima)
    assert L.synthesis_input_bound("s", content, {}, {"market_analyst": 1, "macro_analyst": 1}) is None
    assert L.synthesis_input_bound("s", "no json", {}, {a: 1 for a in L.PHASE3}) is None
    assert L.synthesis_input_bound("s", content, {}, {a: True for a in L.PHASE3}) is None


# --------------------------------------------------------------------------------------- F2: reglas del archivo DEC
def test_symlinked_decision_inside_dir_is_not_accepted(tmp_path):
    d = tmp_path / "decisions"
    d.mkdir()
    (d / "real.md").write_text("AUTORIZA: CORRIDA-LLM S1\n", encoding="utf-8")
    (d / "DEC-998_link.md").symlink_to(d / "real.md")
    assert L.find_authorization("S1", d) is None


def test_symlinked_decision_outside_dir_is_not_accepted(tmp_path):
    d = tmp_path / "decisions"
    d.mkdir()
    out = tmp_path / "outside.md"
    out.write_text("AUTORIZA: CORRIDA-LLM S1\nAUTORIZA: LIBERAR-RESERVA S1\n", encoding="utf-8")
    (d / "DEC-999_link.md").symlink_to(out)
    assert L.find_authorization("S1", d) is None and L.find_release_authorization("S1", d) is None


def test_symlinked_decisions_dir_is_not_accepted(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    (real / "DEC-001_x.md").write_text("AUTORIZA: CORRIDA-LLM S1\n", encoding="utf-8")
    (tmp_path / "decisions").symlink_to(real)
    assert L.find_authorization("S1", tmp_path / "decisions") is None


@pytest.mark.parametrize("line", [" AUTORIZA: CORRIDA-LLM S1", "AUTORIZA: CORRIDA-LLM S1 ", "\tAUTORIZA: CORRIDA-LLM S1",
                                  "AUTORIZA: CORRIDA-LLM S1\t", "AUTORIZA:  CORRIDA-LLM S1",
                                  "AUTORIZA: CORRIDA-LLM S1 ", "AUTORIZA: CORRIDA-LLM S1 \r"])
def test_authorization_line_with_surrounding_whitespace_is_rejected(tmp_path, line):
    d = tmp_path / "decisions"
    d.mkdir()
    (d / "DEC-001_x.md").write_bytes((line + "\n").encode("utf-8"))
    assert L.find_authorization("S1", d) is None


@pytest.mark.parametrize("raw", [b"AUTORIZA: CORRIDA-LLM S1\n", b"AUTORIZA: CORRIDA-LLM S1", b"x\r\nAUTORIZA: CORRIDA-LLM S1\r\n"])
def test_exact_authorization_line_is_accepted(tmp_path, raw):
    d = tmp_path / "decisions"
    d.mkdir()
    (d / "DEC-001_x.md").write_bytes(raw)
    assert L.find_authorization("S1", d) == "DEC-001_x.md"


def test_non_utf8_or_badly_named_decision_is_ignored(tmp_path):
    d = tmp_path / "decisions"
    d.mkdir()
    (d / "DEC-001_x.md").write_bytes(b"\xff\xfe AUTORIZA: CORRIDA-LLM S1\n")
    (d / "DEC-1_x.md").write_text("AUTORIZA: CORRIDA-LLM S1\n", encoding="utf-8")
    (d / "dec-002.md").write_text("AUTORIZA: CORRIDA-LLM S1\n", encoding="utf-8")
    assert L.find_authorization("S1", d) is None


# --------------------------------------------------------------------------------------- O1: reserva huérfana
def _late(minutes=10):
    return lambda: datetime.now(timezone.utc) + timedelta(minutes=minutes)


def test_orphan_reservation_release_is_gated_single_use_and_settles_against_ai_usage(tmp_path, budget, decisions):
    lg = L.LLMRunLedger(tmp_path / "o.db")
    lg.consume_authorization("R1", decisions)
    res = lg.reserve_cycle("c1", "R1", 0.30, budget)
    # una llamada liquidada en ambos registros y otra solo en ai_usage (caída entre los dos)
    rid = res.try_reserve(AGENT_MODELS["market_analyst"], 1000, 1000)
    res.settle(rid, "market_analyst", AGENT_MODELS["market_analyst"], 1000, 1000)
    budget.record("macro_analyst", AGENT_MODELS["macro_analyst"], 2000, 500)
    del res                                                        # caída: sin CLOSE
    lg.close()
    lg = L.LLMRunLedger(tmp_path / "o.db")
    assert lg.committed_usd() == pytest.approx(0.30)
    with pytest.raises(L.LedgerRefused) as e:                      # nunca automática: exige la línea del propietario
        lg.release_orphan("R1", budget, decisions, now=_late())
    assert e.value.code == "LLM_RELEASE_NOT_AUTHORIZED" and lg.committed_usd() == pytest.approx(0.30)
    (decisions / "DEC-998_liberar.md").write_text("AUTORIZA: LIBERAR-RESERVA R1\n", encoding="utf-8")
    out = lg.release_orphan("R1", budget, decisions, now=_late())
    actual = budget.spent_this_month()
    assert out["used_usd"] == pytest.approx(actual, abs=1e-8)
    assert lg.committed_usd() == pytest.approx(actual, abs=1e-8) == pytest.approx(lg.settled_usd(), abs=1e-8)
    kinds = [(e["kind"], e["agent"]) for e in lg.events()]
    assert ("CALL", "RECOVERY") in kinds and kinds[-1][0] == "CLOSE"
    with pytest.raises(L.LedgerRefused) as e:                      # un solo uso
        lg.release_orphan("R1", budget, decisions, now=_late())
    assert e.value.code in ("LLM_NO_ORPHAN_RESERVATION", "LLM_RELEASE_ALREADY_USED")
    for sql in ("DELETE FROM llm_releases", "UPDATE llm_releases SET run_ref='X'"):   # append-only
        with pytest.raises(sqlite3.IntegrityError):
            lg._db.execute(sql)
    lg.close()


def test_release_window_constants_match_adapter_and_runner():
    from swingpilot.ai.provider import CLIENT_TIMEOUT_SECONDS, CYCLE_DEADLINE_SECONDS
    assert CLIENT_TIMEOUT_SECONDS == 60.0
    assert L.ORPHAN_WINDOW_SECONDS == CYCLE_DEADLINE_SECONDS + CLIENT_TIMEOUT_SECONDS + L.ORPHAN_MARGIN_SECONDS
    runner = (Path(__file__).resolve().parents[2] / "harness" / "verification" / "FEAT-022_corrida_real.py").read_text()
    assert "timeout=CLIENT_TIMEOUT_SECONDS" in runner and "timeout=60" not in runner


def test_late_release_never_attributes_ai_usage_outside_window(tmp_path, decisions):
    """QA F4-a: 40 llamadas ordinarias después de la ventana cargaban USD 3.20 → ahora no se atribuyen."""
    b = AIBudget(tmp_path / "b.db")
    lg = L.LLMRunLedger(tmp_path / "o.db")
    lg.consume_authorization("R1", decisions)
    lg.reserve_cycle("c1", "R1", 0.30, b)
    later = AIBudget(tmp_path / "b.db", now=_late(30))
    for _ in range(40):
        later.record("market_analyst", AGENT_MODELS["market_analyst"], _tin(0.08), 0)
    assert later.spent_this_month() > 1.0
    (decisions / "DEC-998_liberar.md").write_text("AUTORIZA: LIBERAR-RESERVA R1\n", encoding="utf-8")
    out = lg.release_orphan("R1", b, decisions, now=_late(60))
    assert out["used_usd"] == 0 and out["released_usd"] == pytest.approx(0.30)
    assert lg.committed_usd() == 0
    for x in (b, later, lg):
        x.close()


def test_release_of_possibly_live_reservation_is_refused(tmp_path, budget, decisions):
    """QA F4-b: liberar una reserva viva → se niega hasta que vence la ventana; el ciclo vivo cierra normal."""
    lg = L.LLMRunLedger(tmp_path / "o.db")
    lg.consume_authorization("R1", decisions)
    res = lg.reserve_cycle("c1", "R1", 0.30, budget)
    (decisions / "DEC-998_liberar.md").write_text("AUTORIZA: LIBERAR-RESERVA R1\n", encoding="utf-8")
    for now in (None, lambda: datetime.now(timezone.utc) + timedelta(seconds=L.ORPHAN_WINDOW_SECONDS - 5)):
        with pytest.raises(L.LedgerRefused) as e:
            lg.release_orphan("R1", budget, decisions, now=now)
        assert e.value.code == "LLM_RESERVATION_MAYBE_LIVE"
    assert lg.committed_usd() == pytest.approx(0.30)
    res.close()                                                    # sin IntegrityError
    assert lg.committed_usd() == 0
    lg.close()


def test_in_flight_attempt_at_crash_is_billed_at_its_estimate(tmp_path, budget, decisions):
    """QA F4-c: un envío en curso al caer (sin fila en ai_usage) se cobra a su estimación."""
    lg = L.LLMRunLedger(tmp_path / "o.db")
    lg.consume_authorization("R1", decisions)
    res = lg.reserve_cycle("c1", "R1", 0.30, budget)
    model = AGENT_MODELS["decision_synthesis"]
    rid = res.try_reserve(model, 20000, 8000)                     # PENDING escrito antes del envío
    est = L.to_nano(call_cost_usd(model, 20000, 8000))
    r2 = res.try_reserve(AGENT_MODELS["market_analyst"], 1000, 1000)
    res.release(r2)                                                # intento sin respuesta: VOID, no se cobra
    assert [e["kind"] for e in lg.events()] == ["RESERVE", "PENDING", "PENDING", "VOID"]
    assert rid is not None
    del res                                                        # caída con la síntesis en curso
    (decisions / "DEC-998_liberar.md").write_text("AUTORIZA: LIBERAR-RESERVA R1\n", encoding="utf-8")
    out = lg.release_orphan("R1", budget, decisions, now=_late())
    assert L.to_nano(out["used_usd"]) == est and lg.settled_usd() == pytest.approx(est / L.NANO)
    lg.close()


# --------------------------------------------------------------------------------------- F3: sobrecosto
def test_number_dense_phase3_output_bound_covers_separators():
    dense = {"sources": [], "levels": list(range(1000))}          # JSON compacto: 1 espacio por número
    compact = json.dumps(dense, separators=(",", ":"))
    for ratio in (1.4, 1.7, 2.0):                                  # bytes de la salida / output_tokens
        t = int(len(compact) / ratio)
        content = json.dumps({"context": {"phase2": {}, "inputs": {a: dense for a in L.PHASE3}}}, ensure_ascii=False)
        b = L.synthesis_input_bound("", content, {}, {a: t for a in L.PHASE3})
        sep = L.separator_bytes(dense)
        assert sep == len(json.dumps(dense)) - len(compact) >= 1000
        static = L._bytes(json.dumps({"context": {"phase2": {}, "inputs": {}}})) + L._bytes({}) + L.REQUEST_MARGIN_TOKENS
        assert b == static + 3 * (max(-(-t * 5 // 4), t + sep) + L.ENVELOPE_MARGIN_BYTES)
        assert b - static >= 3 * (t + sep)                         # cubre el texto reembebido (+1 token por espacio)


def _tin(usd, agent="market_analyst"):
    """Tokens de entrada que cuestan ~`usd` con el modelo del agente."""
    return int(usd / call_cost_usd(AGENT_MODELS[agent], 1_000_000, 0) * 1_000_000) + 1


def _cycle(tmp_path, budget, decisions, amount, seen=None, prior=0.0):
    lg = L.LLMRunLedger(tmp_path / "ov.db", on_warning=(seen.append if seen is not None else None))
    if prior:
        spend(lg, budget, decisions, "R2", prior)
    lg.consume_authorization("R1", decisions)
    return lg, lg.reserve_cycle("c1", "R1", amount, budget)


def test_overrun_is_recorded_and_released_never_negative(tmp_path, budget, decisions):
    lg, res = _cycle(tmp_path, budget, decisions, 0.02)
    m = AGENT_MODELS["market_analyst"]
    rid = res.try_reserve(m, 100, 100)
    res.settle(rid, "market_analyst", m, _tin(0.05), 8000)            # mucho más que lo estimado
    ov = [e for e in lg.events() if e["kind"] == "OVERRUN"]
    assert len(ov) == 1 and ov[0]["amount_nano"] > 0 and res.overruns
    assert res.used_nano > res.reserved_nano
    res.close()
    assert [e for e in lg.events() if e["kind"] == "CLOSE"][0]["amount_nano"] == 0
    lg.close()


def test_gated_cycle_report_released_is_clamped_at_zero(tmp_path, regs, ledger, budget, decisions):
    big = lambda agent: NS(stop_reason="end_turn", stop_details=None, model=AGENT_MODELS[agent],  # noqa: E731
                           content=[NS(type="text", text=json.dumps(__import__("test_orchestrator").BODIES[agent]))],
                           usage=NS(input_tokens=3_000_000, output_tokens=8000))
    client = RoutingClient(market_analyst=[big("market_analyst")], decision_synthesis=synth_from_candidate)
    rep = gated(tmp_path, regs, client, ledger, budget, decisions)
    assert rep.ledger["released_usd"] >= 0 and rep.ledger["overruns"]


def test_warning_fires_on_overrun(tmp_path, budget, decisions):
    seen = []
    lg, res = _cycle(tmp_path, budget, decisions, 0.05, seen, prior=0.34)   # 0.39 comprometido: sin aviso
    assert seen == []
    m = AGENT_MODELS["market_analyst"]
    rid = res.try_reserve(m, 100, 100)
    res.settle(rid, "market_analyst", m, _tin(0.07), 0)            # ≈ 0.07 > estimación → 0.41
    assert len(seen) == 1 and seen[0] >= 0.40 and lg.warning_sent() and not res.cap_reached
    lg.close()


def test_cap_reached_by_overrun_blocks_next_call_and_cycle_fails_closed(tmp_path, budget, decisions):
    lg, res = _cycle(tmp_path, budget, decisions, 0.05, prior=0.40)
    m = AGENT_MODELS["market_analyst"]
    rid = res.try_reserve(m, 100, 100)
    res.settle(rid, "market_analyst", m, _tin(0.15), 0)            # ≈ 0.15: el comprometido supera 0.50
    assert res.cap_reached and lg.committed_usd() >= L.LEDGER_CAP_USD
    assert res.try_reserve(m, 10, 10) is None                     # ninguna llamada más
    lg.close()


def test_gated_cycle_fails_closed_when_overrun_reaches_cap(tmp_path, regs, ledger, budget, decisions):
    spend(ledger, budget, decisions, "R2", 0.05)
    huge = NS(stop_reason="end_turn", stop_details=None, model=AGENT_MODELS["market_analyst"],
              content=[NS(type="text", text=json.dumps(__import__("test_orchestrator").BODIES["market_analyst"]))],
              usage=NS(input_tokens=_tin(1.0), output_tokens=0))           # ≈ USD 1: supera el tope
    client = RoutingClient(market_analyst=[huge], decision_synthesis=synth_from_candidate)
    rep = gated(tmp_path, regs, client, ledger, budget, decisions)
    assert rep.ledger["cap_reached"] and rep.outcome != "PROPOSAL_EMITTED"
    assert "decision_synthesis" not in client.agents_called() or \
        client.agents_called().count("decision_synthesis") == 0


def test_release_orphan_refuses_closed_reservation(ledger, budget, decisions):
    spend(ledger, budget, decisions, "R1", 0.01)
    (decisions / "DEC-998_liberar.md").write_text("AUTORIZA: LIBERAR-RESERVA R1\n", encoding="utf-8")
    with pytest.raises(L.LedgerRefused) as e:
        ledger.release_orphan("R1", budget, decisions)
    assert e.value.code == "LLM_NO_ORPHAN_RESERVATION"


# --------------------------------------------------------------------------------------- F5 / O-D2-1 (rework 3)
def _adapter_cycle(tmp_path, budget, decisions, script):
    lg, res = _cycle(tmp_path, budget, decisions, 0.30)
    client = RoutingClient(market_analyst=script)
    a = AIProviderAdapter(client, sleep=lambda s: None, budget=res)
    a.call_agent("market_analyst", system="s", user_content=json.dumps({"agent": "market_analyst"}),
                 output_schema={"type": "object"})
    return lg, res, client


def _ai_usage_rows(budget):
    return budget._db.execute("SELECT cost_usd, estimated FROM ai_usage").fetchall()


def test_f5_two_timeouts_settle_at_sum_of_estimates(tmp_path, budget, decisions):
    t = anthropic.APITimeoutError(request=REQ)
    lg, res, client = _adapter_cycle(tmp_path, budget, decisions, [t, t])
    assert len(client.calls) == 2
    pend = [e["amount_nano"] for e in lg.events() if e["kind"] == "PENDING"]
    calls = [e for e in lg.events() if e["kind"] == "CALL"]
    assert len(pend) == 2 and len(calls) == 2 and all(e["estimated"] == 1 for e in calls)
    assert not [e for e in lg.events() if e["kind"] == "VOID"]
    assert res.used_nano == sum(pend) == sum(e["amount_nano"] for e in calls)
    rows = _ai_usage_rows(budget)
    assert len(rows) == 2 and all(r[1] == 1 for r in rows)
    assert L.to_nano(sum(r[0] for r in rows)) == pytest.approx(sum(pend), abs=2)
    assert budget._inflight == {}
    res.close()
    lg.close()


@pytest.mark.parametrize("status", [400, 429, 529])
def test_f5_http_error_response_is_void_at_zero(tmp_path, budget, decisions, status):
    import httpx2 as httpx
    cls = {400: anthropic.BadRequestError, 429: anthropic.RateLimitError, 529: anthropic.InternalServerError}[status]
    err = cls("x", response=httpx.Response(status, request=REQ), body=None)
    lg, res, _ = _adapter_cycle(tmp_path, budget, decisions, [err, err])
    voids = [e for e in lg.events() if e["kind"] == "VOID"]
    assert voids and all(e["amount_nano"] == 0 for e in voids)
    assert not [e for e in lg.events() if e["kind"] == "CALL"]
    assert res.used_nano == 0 and _ai_usage_rows(budget) == [] and budget._inflight == {}
    res.close()
    lg.close()


def test_od21_separator_bytes_covers_exponent_number_rewriting():
    raw = '{"levels":[1e9,2.5E-7,1e+21,3],"x":1E5}'                 # texto del modelo
    obj = json.loads(raw)
    reser = json.dumps(obj, ensure_ascii=False)                    # serializador de la síntesis
    growth = len(reser.encode()) - len(raw.encode())
    assert growth > len(json.dumps(obj)) - len(json.dumps(obj, separators=(",", ":")))   # no solo separadores
    assert L.separator_bytes(obj, len(raw.encode())) == growth
    assert L.separator_bytes(obj) >= growth                        # sin original: cota superior
    assert L.separator_bytes(obj, len(reser.encode()) + 50) == 0   # nunca negativo
    t = 10
    content = json.dumps({"context": {"phase2": {}, "inputs": {a: obj for a in L.PHASE3}}}, ensure_ascii=False)
    b = L.synthesis_input_bound("", content, {}, {a: t for a in L.PHASE3})
    static = L._bytes(json.dumps({"context": {"phase2": {}, "inputs": {}}})) + L._bytes({}) + L.REQUEST_MARGIN_TOKENS
    assert b - static >= 3 * (t + growth)
