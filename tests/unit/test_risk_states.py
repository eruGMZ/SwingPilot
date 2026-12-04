"""FEAT-024 — Estados, bloqueos y modo seguro del Risk Manager (AC-024-1..8).

TC-PARAM-005, TC-REC-009 (parte del Risk Manager), TC-AI-007; TC-RM-09..13.
Sin LLM reales (clientes de prueba), red, Telegram, Binance ni órdenes.
"""
import sqlite3
import sys
from datetime import datetime, timezone
from decimal import Decimal as D
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests" / "unit"))

from swingpilot.audit.event_store import RiskAuditStore  # noqa: E402
from swingpilot.risk import RiskManager  # noqa: E402
from swingpilot.risk.states import LOSS_STREAK_STEPS, RiskStateError, RiskStateMachine  # noqa: E402
from test_risk_manager import Ops, acct, proposal, rejected  # noqa: E402
from swingpilot.risk.account import FixtureAccountProvider  # noqa: E402


class Clock:
    def __init__(self, dt=datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)):
        self.now = dt

    def __call__(self):
        return self.now


@pytest.fixture
def env(tmp_path):
    audit = RiskAuditStore(tmp_path / "audit.db")
    clock = Clock()
    sm = RiskStateMachine(tmp_path / "var" / "state.db", owner_id="owner", audit_store=audit, clock=clock)
    yield sm, audit, clock, tmp_path
    sm.close()
    audit.close()


def _events(audit, t):
    rows = audit._db.execute("SELECT event_json FROM risk_audit_events WHERE event_type=? ORDER BY seq",
                             (t,)).fetchall()
    import json
    return [json.loads(r[0]) for r in rows]


EVID = {"verified": "FX USDT/MXN y saldos", "timestamp_utc": "2026-12-03T12:00:00Z", "source": "PAPER_LEDGER"}


def ready(sm):
    sm.confirm_startup("owner")
    sm.start_paper(D("20"))


def close_trades(sm, pnls):
    for i, p in enumerate(pnls):
        sm.on_position_opened(f"op{i}", D("54000"))
        sm.on_position_closed(f"op{i}", D(str(p)))


# ------------------------------------------------------------- AC-024-1 causas coexistentes
def test_causes_coexist_and_release_is_selective(env):
    sm, audit, *_ = env
    ready(sm)
    assert sm.states() == ["ACTIVE"]
    sm.on_equity_update(D("2850"))                 # 5 % → MONTHLY_DRAWDOWN_LOCK
    sm.activate_data_unavailable("FX vencido")
    sm.on_unlisted_transition("op9", "PROPOSED", "POSITION_OPEN")
    assert sm.states() == ["DATA_UNAVAILABLE", "MANUAL_REVIEW", "MONTHLY_DRAWDOWN_LOCK"]
    sm.release_manual_review("owner")
    assert sm.states() == ["DATA_UNAVAILABLE", "MONTHLY_DRAWDOWN_LOCK"]
    sm.release_data_unavailable(EVID)
    assert sm.states() == ["MONTHLY_DRAWDOWN_LOCK"] and not sm.entries_allowed()
    assert len(_events(audit, "LOCK_ACTIVATED")) == 4 and len(_events(audit, "LOCK_RELEASED")) == 3  # + arranque y salida de modo seguro
    with pytest.raises(RiskStateError):
        sm.release_manual_review("owner")          # no estaba activo


# ------------------------------------------------------------- AC-024-2 drawdown / racha / límite mensual
def test_paper_baseline_3000_mxn_conversion_audited(env):
    sm, audit, *_ = env
    sm.confirm_startup("owner")
    assert sm.start_paper(D("20")) == D("150")
    assert sm.monthly_baseline_mxn() == D("3000")
    ev = _events(audit, "EQUITY_UPDATE")[-1]
    assert ev["inputs"]["fx_usdt_mxn"] == "20" and ev["result"]["initial_capital_usdt"] == "150"
    with pytest.raises(RiskStateError):
        sm.start_paper(D("18"))


def test_baseline_frozen_within_month_and_new_month_freezes_new(env):     # TC-RM-09
    sm, audit, clock, _ = env
    ready(sm)
    assert sm.on_equity_update(D("3300")) == D("-10")   # referencia no se mueve con ganancias
    assert sm.monthly_baseline_mxn() == D("3000")
    assert sm.on_equity_update(D("2851")) < 5 and sm.entries_allowed()
    assert sm.on_equity_update(D("2850")) == D("5")
    assert "MONTHLY_DRAWDOWN_LOCK" in sm.states()
    clock.now = datetime(2027, 1, 1, 0, 0, tzinfo=timezone.utc)
    assert "MONTHLY_DRAWDOWN_LOCK" in sm.states()       # el cambio de mes NO lo libera
    sm.on_equity_update(D("2900"))
    assert sm.monthly_baseline_mxn() == D("2900")
    sm.release_monthly_drawdown_lock("owner")
    assert sm.entries_allowed()


def test_drawdown_lock_triggers_pending_entry_hook(tmp_path):
    calls = []
    sm = RiskStateMachine(tmp_path / "s.db", owner_id="owner", audit_store=RiskAuditStore(tmp_path / "a.db"), clock=Clock(),
                          cancel_pending_entries=lambda: calls.append(1))
    ready(sm)
    sm.on_equity_update(D("2800"))
    sm.on_equity_update(D("2700"))
    assert calls == [1]                                 # AC-024-8: gancho invocado una vez (IMPL-5)


def test_loss_streak_three_losses_zero_neutral_win_resets(env):           # TC-RM-10
    sm, *_ = env
    ready(sm)
    close_trades(sm, [-1, -1, 0, 1, -1, -1])
    assert "LOSS_STREAK_LOCK" not in sm.states()
    close_trades(sm, [0, -2])
    assert "LOSS_STREAK_LOCK" in sm.states()


def test_loss_streak_release_requires_four_steps_in_order(env):          # TC-RM-11
    sm, audit, clock, _ = env
    ready(sm)
    close_trades(sm, [-1, -1, -1])
    clock.now = datetime(2027, 6, 1, tzinfo=timezone.utc)                   # el tiempo no libera
    assert "LOSS_STREAK_LOCK" in sm.states()
    with pytest.raises(RiskStateError):
        sm.record_loss_streak_step(LOSS_STREAK_STEPS[3], "owner")
    for step in LOSS_STREAK_STEPS[:3]:
        sm.record_loss_streak_step(step, "owner")
        assert "LOSS_STREAK_LOCK" in sm.states()
    sm.record_loss_streak_step(LOSS_STREAK_STEPS[3], "owner")
    assert "LOSS_STREAK_LOCK" not in sm.states()
    assert _events(audit, "LOCK_RELEASED")[-1]["inputs"]["steps"] == list(LOSS_STREAK_STEPS)


def test_tc_param_005_monthly_limit_auto_release_on_month_change(env):  # TC-RM-13
    sm, audit, clock, _ = env
    ready(sm)
    close_trades(sm, [1] * 7)
    assert sm.monthly_trade_count() == 7 and sm.entries_allowed()
    close_trades(sm, [-1])
    sm.activate_exchange_desync("saldo distinto")
    assert {"MONTHLY_TRADE_LIMIT_LOCK", "EXCHANGE_DESYNC"} <= set(sm.states())
    clock.now = datetime(2027, 1, 1, 0, 0, 1, tzinfo=timezone.utc)
    assert sm.states() == ["EXCHANGE_DESYNC"]           # los demás bloqueos se mantienen
    assert sm.monthly_trade_count() == 0
    last = sm.pending_notifications()[-1]
    assert last["id"] and {k: v for k, v in last.items() if k != "id"} == {"type": "MONTHLY_TRADE_LIMIT_RELEASED",
                                                                         "month": "2027-01"}
    assert "DEC-010" in _events(audit, "LOCK_RELEASED")[-1]["reason"]


# ------------------------------------------------------------- AC-024-3 DATA/DESYNC/MANUAL_REVIEW, Q57
def test_manual_review_sources_and_telegram_failure_does_not_activate(env):
    sm, *_ = env
    ready(sm)
    assert sm.on_authorization_send_failure("op1") == "INVALIDATED"
    assert sm.states() == ["ACTIVE"] and sm.entries_allowed()
    sm.on_failure_with_preserved_state("op2", "ENTRY_PENDING", "timeout")
    assert sm.states() == ["MANUAL_REVIEW"]
    sm.release_manual_review("owner")
    sm.activate_exchange_desync("x")
    sm.record_desync_reconciliation(EVID)
    sm.confirm_desync_release("owner")
    assert sm.states() == ["ACTIVE"]


# ------------------------------------------------------------- AC-024-4 protección e INV-009
def test_protection_available_in_every_state_and_stop_never_widens(env):  # TC-RM-12
    sm, audit, *_ = env
    sm.on_position_opened("op1", D("54000"))
    for f in (lambda: sm.activate_data_unavailable("x"), lambda: sm.activate_exchange_desync("y"),
              lambda: sm.on_unlisted_transition("op1", "A", "B")):
        f()
        assert sm.protective_actions_allowed()
    assert sm.validate_stop_adjustment("op1", D("54500")) is True
    assert sm.validate_stop_adjustment("op1", D("53999")) is False         # amplía el riesgo
    assert sm.validate_stop_adjustment("unknown", D("60000")) is False      # sin stop inicial
    evs = _events(audit, "STOP_LOSS_MODIFICATION")
    assert [e["result"]["accepted"] for e in evs] == [True, False, False]
    assert evs[0]["operation_id"] == "op1"


# ------------------------------------------------------------- AC-024-5 modo seguro
def test_tc_rec_009_safe_mode_until_owner_confirms(env):
    sm, *_ = env
    assert sm.safe_mode and sm.pre_phase3_block() == "SAFE_MODE" and not sm.entries_allowed()
    assert sm.active_locks() == ["SAFE_MODE"]
    with pytest.raises(RiskStateError):
        sm.confirm_startup("")
    sm.confirm_startup("owner")
    assert sm.pre_phase3_block() is None


# ------------------------------------------------------------- AC-024-6 durable
def test_state_survives_restart_and_safe_mode_returns(env):
    sm, audit, clock, tmp = env
    ready(sm)
    sm.on_equity_update(D("2850"))
    close_trades(sm, [-1, -1, -1])
    sm.record_loss_streak_step(LOSS_STREAK_STEPS[0], "owner")
    sm.close()
    sm2 = RiskStateMachine(tmp / "var" / "state.db", owner_id="owner", audit_store=audit, clock=clock)
    assert set(sm2.states()) == {"MONTHLY_DRAWDOWN_LOCK", "LOSS_STREAK_LOCK"}
    assert sm2.safe_mode and sm2.monthly_trade_count() == 3 and sm2.monthly_baseline_mxn() == D("3000")
    sm2.record_loss_streak_step(LOSS_STREAK_STEPS[1], "owner")              # continúa los pasos
    sm2.close()


def test_write_failure_leaves_state_unchanged(env):
    sm, audit, *_ = env
    ready(sm)
    n = audit.count()
    sm._db.execute("CREATE TRIGGER block_write BEFORE UPDATE ON risk_state BEGIN SELECT RAISE(ABORT,'io'); END")
    with pytest.raises(sqlite3.DatabaseError):
        sm.activate_data_unavailable("x")
    assert sm.states() == ["ACTIVE"] and audit.count() == n                 # nada se audita ni cambia


# ------------------------------------------------------------- integración con el Risk Manager (8/9/11)
def _rm(sm):
    return RiskManager(account_provider=FixtureAccountProvider(acct()), lock_set=sm, operation_store=Ops(),
                       monthly_state=sm, clock=lambda: datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc))


def test_real_state_feeds_checks_8_9_11(env):
    sm, *_ = env
    rejected(_rm(sm).evaluate(proposal()), 8, "INV-012")      # sin referencia mensual → Fail-Closed
    sm.start_paper(D("20"))
    rejected(_rm(sm).evaluate(proposal()), 11)                # modo seguro
    sm.confirm_startup("owner")
    assert _rm(sm).evaluate(proposal())["result"] == "RISK_APPROVED"
    close_trades(sm, [1] * 8)
    rejected(_rm(sm).evaluate(proposal()), 9, "INV-010")      # TC-RM-13
    out = _rm(sm).evaluate(proposal())
    assert out["result"] == "RISK_REJECTED"


def test_drawdown_lock_rejected_by_check_11_with_inv_002(env):           # TC-RM-09
    sm, *_ = env
    ready(sm)
    sm.on_equity_update(D("2850"))
    sm.on_equity_update(D("3000"))                       # recupera, pero el bloqueo sigue
    rejected(_rm(sm).evaluate(proposal()), 11, "INV-002")


# ------------------------------------------------------------- AC-024-7 control previo a la Fase 3
from test_engines import FakeStrategy, build_cycle, market, regs  # noqa: E402,F401


@pytest.mark.parametrize("mode", ["PAPER", "LIVE"])
def test_tc_ai_007_paper_live_use_risk_states_without_llm(env, regs, mode):  # noqa: F811
    sm, _, _, tmp = env
    cyc, client, _ = build_cycle(tmp, regs, [FakeStrategy()])
    cyc.risk_states = sm
    rep = cyc.run(market(), mode=mode)                   # modo seguro activo
    assert rep.outcome == "NO_SETUP" and rep.llm_calls == 0
    ns = rep.events[-1]["payload"]
    assert (ns["reason_code"], ns["reason_detail"]) == ("PRE_PHASE3_BLOCK", "SAFE_MODE")


def test_research_keeps_impl3_behaviour(env, regs):  # noqa: F811
    sm, _, _, tmp = env
    cyc, client, _ = build_cycle(tmp, regs, [FakeStrategy(status="RESEARCH")])
    cyc.risk_states = sm                                 # modo seguro activo, pero no se consulta
    rep = cyc.run(market(), mode="RESEARCH")
    assert rep.outcome == "PROPOSAL_EMITTED"


class _Broken:
    def pre_phase3_block(self):
        raise RuntimeError("db")


def test_unverifiable_risk_state_blocks_fail_closed(tmp_path, regs):  # noqa: F811
    cyc, client, _ = build_cycle(tmp_path, regs, [FakeStrategy()])
    cyc.risk_states = _Broken()
    rep = cyc.run(market(), mode="PAPER")
    assert rep.llm_calls == 0 and rep.events[-1]["payload"]["reason_detail"] == "DATA_UNAVAILABLE"


# ------------------------------------------------------------- QA FEAT-024 (fixes 1–9)
@pytest.mark.parametrize("lock,inv", [("MONTHLY_DRAWDOWN_LOCK", "INV-002"), ("MONTHLY_TRADE_LIMIT_LOCK", "INV-010"),
                                      ("LOSS_STREAK_LOCK", "INV-011"), ("DATA_UNAVAILABLE", "INV-012"),
                                      ("EXCHANGE_DESYNC", "INV-012"), ("MANUAL_REVIEW", "INV-012"),
                                      ("SAFE_MODE", "INV-012"), ("LOCK_DESCONOCIDO", "INV-012")])
def test_check_11_invariant_per_lock(lock, inv):                       # fix 1
    from test_risk_manager import rm
    rejected(rm(locks=[lock]).evaluate(proposal()), 11, inv)


def test_paper_without_risk_states_blocks_without_llm(tmp_path, regs):  # noqa: F811  fix 2
    cyc, client, _ = build_cycle(tmp_path, regs, [FakeStrategy()])
    cyc.risk_states = None
    rep = cyc.run(market(), mode="PAPER")
    assert rep.llm_calls == 0 and client.calls == []
    assert rep.events[-1]["payload"]["reason_detail"] == "DATA_UNAVAILABLE"


@pytest.mark.parametrize("bad", [None, "ok", {}, {"verified": "x", "timestamp_utc": "t"},
                                 {"verified": "", "timestamp_utc": "t", "source": "s"}])
def test_condition_release_requires_structured_evidence(env, bad):      # fix 3
    sm, *_ = env
    sm.activate_data_unavailable("x")
    with pytest.raises(RiskStateError):
        sm.release_data_unavailable(bad)
    sm.activate_exchange_desync("y")
    with pytest.raises(RiskStateError):
        sm.record_desync_reconciliation(bad)
    assert {"DATA_UNAVAILABLE", "EXCHANGE_DESYNC"} <= set(sm.states())


def test_data_unavailable_release_records_evidence(env):
    sm, audit, *_ = env
    sm.activate_data_unavailable("x")
    sm.release_data_unavailable(EVID)
    assert "DATA_UNAVAILABLE" not in sm.states()
    assert _events(audit, "LOCK_RELEASED")[-1]["inputs"]["evidence"] == EVID


@pytest.mark.parametrize("order", ["recon_first", "owner_first"])
def test_exchange_desync_needs_reconciliation_and_owner(env, order):
    sm, audit, *_ = env
    sm.activate_exchange_desync("saldo distinto")
    steps = [lambda: sm.record_desync_reconciliation(EVID), lambda: sm.confirm_desync_release("owner")]
    if order == "owner_first":
        steps.reverse()
    steps[0]()
    assert "EXCHANGE_DESYNC" in sm.states()
    steps[1]()
    assert "EXCHANGE_DESYNC" not in sm.states()
    rel = _events(audit, "LOCK_RELEASED")[-1]
    assert rel["inputs"] == {"evidence": EVID, "owner_id": "owner"}


def test_new_desync_discards_previous_partial_release(env):
    sm, *_ = env
    sm.activate_exchange_desync("a")
    sm.record_desync_reconciliation(EVID)
    sm.activate_exchange_desync("b")                    # nueva discrepancia
    sm.confirm_desync_release("owner")
    assert "EXCHANGE_DESYNC" in sm.states()
    with pytest.raises(RiskStateError):
        sm.confirm_desync_release("")


def test_start_paper_refuses_when_baseline_frozen(env):                # fix 5
    sm, *_ = env
    sm.on_equity_update(D("3100"))
    with pytest.raises(RiskStateError, match="congelado"):
        sm.start_paper(D("20"))
    assert sm.monthly_baseline_mxn() == D("3100")


def test_second_open_activates_manual_review_and_unknown_close_rejected(env):  # fix 6
    sm, *_ = env
    ready(sm)
    sm.on_position_opened("op1", D("54000"))
    with pytest.raises(RiskStateError, match="INV-003"):
        sm.on_position_opened("op2", D("54000"))
    assert set(sm.states()) == {"POSITION_OPEN", "MANUAL_REVIEW"}
    with pytest.raises(RiskStateError, match="desconocida"):
        sm.on_position_closed("op2", D("-1"))
    assert "POSITION_OPEN" in sm.states() and sm.monthly_trade_count() == 0


def test_naive_clock_rejected(tmp_path):                                # fix 7
    with pytest.raises(RiskStateError, match="aware"):
        RiskStateMachine(tmp_path / "s.db", owner_id="owner", audit_store=RiskAuditStore(tmp_path / "a.db"),
                         clock=lambda: datetime(2026, 12, 3, 12, 0))


def test_safe_mode_exit_and_loss_streak_steps_audited(env):            # fix 8
    sm, audit, *_ = env
    ready(sm)
    exit_ev = [e for e in _events(audit, "LOCK_RELEASED") if e["result"].get("stage") == "SAFE_MODE_EXIT"]
    assert len(exit_ev) == 1 and exit_ev[0]["inputs"]["owner_id"] == "owner"
    with pytest.raises(RiskStateError):
        sm.confirm_startup("owner")                     # ya no está en modo seguro
    close_trades(sm, [-1, -1, -1])
    for step in LOSS_STREAK_STEPS:
        sm.record_loss_streak_step(step, "owner")
    steps = [e for e in _events(audit, "LOCK_RELEASED") if e["result"].get("stage") == "LOSS_STREAK_RELEASE_STEP"]
    assert [e["inputs"]["step"] for e in steps] == list(LOSS_STREAK_STEPS)
    assert all(e["inputs"]["owner_id"] == "owner" for e in steps)
    assert [e["result"]["released"] for e in steps] == [False, False, False, True]


def test_initialization_vs_restart_distinguishable(env):               # fix 9
    sm, audit, clock, tmp = env
    first = [e["result"]["stage"] for e in _events(audit, "LOCK_ACTIVATED") if "stage" in e["result"]]
    assert first == ["STATE_INITIALIZED"]
    sm.close()
    RiskStateMachine(tmp / "var" / "state.db", owner_id="owner", audit_store=audit, clock=clock).close()
    stages = [e["result"]["stage"] for e in _events(audit, "LOCK_ACTIVATED") if "stage" in e["result"]]
    assert stages == ["STATE_INITIALIZED", "SAFE_MODE"]
    RiskStateMachine(tmp / "other.db", owner_id="owner", audit_store=audit, clock=clock).close()   # base perdida/vacía
    stages = [e["result"]["stage"] for e in _events(audit, "LOCK_ACTIVATED") if "stage" in e["result"]]
    assert stages[-1] == "STATE_INITIALIZED"
