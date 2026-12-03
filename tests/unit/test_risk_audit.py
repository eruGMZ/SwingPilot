"""FEAT-025 — Auditoría del Risk Manager (AC-025-1..3; TC-SEC-004; TC-RM SINTÉTICO).

Sin red, sin LLM, sin órdenes. Los eventos sintéticos tienen la forma de IMPL-5.
"""
import re
import sqlite3
import sys
from datetime import timedelta
from decimal import Decimal as D
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests" / "unit"))

from swingpilot.audit.event_store import (RISK_AUDIT_REQUIRED, EventStoreError,  # noqa: E402
                                          RiskAuditStore)
from swingpilot.risk import reconstruct_decision  # noqa: E402
from swingpilot.risk.audit import make_event  # noqa: E402
from swingpilot.risk.synthetic import (MarketUpdate, OrderFilled, PositionClose,  # noqa: E402
                                       SyntheticLedger)
from test_risk_manager import NOW, Monthly, acct, proposal, rm  # noqa: E402


@pytest.fixture
def store(tmp_path):
    s = RiskAuditStore(tmp_path / "audit.db")
    yield s
    s.close()


def _types(events):
    return [e["event_type"] for e in events]


# ------------------------------------------------------------- AC-025-1 campos de §6
def test_approved_decision_emits_full_section6_events(store):
    p = proposal()
    out = rm(audit_store=store).evaluate(p)
    evs = store.by_correlation(p["correlation_id"])
    assert out["result"] == "RISK_APPROVED"
    assert _types(evs) == ["EQUITY_UPDATE", "RISK_BUDGET_CALCULATION", "POSITION_SIZING",
                           "DRAWDOWN_UPDATE", "TRADE_VALIDATION"]
    for e in evs:
        assert set(RISK_AUDIT_REQUIRED) <= set(e)
        assert e["component"] == "RISK_MANAGER" and e["component_version"] == "1.0.0"
        assert e["policy_version"] == "1.0.0" and e["account_source"] == "FIXTURE"
        assert e["formula_applied"] and e["inputs"] and e["result"]
        assert e["risk_manager_state_before"] == ["NORMAL"] and e["risk_manager_state_after"] == ["NORMAL"]
        assert "operation_id" in e  # null hasta que exista la operación (REQ-G-037, FEAT-026)
    # cadena causal: el primero lo causa la propuesta; cada uno el anterior
    assert evs[0]["causation_id"] == p["proposal_id"]
    assert all(b["causation_id"] == a["audit_event_id"] for a, b in zip(evs, evs[1:]))
    assert evs[-1]["decision"] == "APPROVED"


def test_rejection_and_fail_closed_decisions_recorded(store):
    p = proposal()
    rm(audit_store=store, locks=["LOSS_STREAK_LOCK"]).evaluate(p)
    last = store.by_correlation(p["correlation_id"])[-1]
    assert last["event_type"] == "TRADE_REJECTION" and last["decision"] == "REJECTED"
    assert last["risk_manager_state_before"] == ["LOSS_STREAK_LOCK"]
    p2 = proposal()
    rm(acct(fx_timestamp_utc=NOW - timedelta(minutes=10)), audit_store=store).evaluate(p2)
    evs = store.by_correlation(p2["correlation_id"])
    assert _types(evs) == ["TRADE_REJECTION"] and evs[0]["decision"] == "BLOCKED"
    assert evs[0]["result"]["fail_closed"] is True


def test_balance_reduction_is_audited(store):
    p = proposal()
    rm(acct(cash_usdt=D("50"), btc_total=D("0.002")), audit_store=store).evaluate(p)
    sizing = [e for e in store.by_correlation(p["correlation_id"]) if e["event_type"] == "POSITION_SIZING"]
    assert [s["result"]["stage"] for s in sizing] == ["INITIAL", "BALANCE_REDUCTION"]
    assert "Q55" in sizing[1]["reason"]


# ------------------------------------------------------------- AC-025-2 inmutabilidad y reconstrucción
def test_tc_sec_004_update_and_delete_forbidden(store, tmp_path):
    rm(audit_store=store).evaluate(proposal())
    db = sqlite3.connect(tmp_path / "audit.db")
    with pytest.raises(sqlite3.DatabaseError, match="UPDATE prohibido"):
        db.execute("UPDATE risk_audit_events SET event_json='{}'")
    with pytest.raises(sqlite3.DatabaseError, match="DELETE prohibido"):
        db.execute("DELETE FROM risk_audit_events")
    db.close()


def test_duplicate_id_incomplete_and_unknown_type_rejected(store):
    e = make_event(event_type="EQUITY_UPDATE", correlation_id="c", causation_id=None, timestamp_utc="t",
                   inputs={"a": 1}, formula="f", result={"r": 1}, state_before=[], state_after=[],
                   account_source="FIXTURE")
    store.append(e)
    with pytest.raises(sqlite3.IntegrityError):
        store.append(e)  # nunca se sobrescribe
    bad = dict(e, audit_event_id="x2")
    del bad["account_source"]
    with pytest.raises(EventStoreError):
        store.append(bad)
    with pytest.raises(EventStoreError):
        store.append(dict(e, audit_event_id="x3", event_type="RISK_REQUIRES_REVIEW"))


def test_decision_reconstructed_from_records_only(store):
    p = proposal()
    out = rm(acct(cash_usdt=D("50"), btc_total=D("0.002")), audit_store=store).evaluate(p)
    rec = reconstruct_decision(store.by_correlation(p["correlation_id"]))
    assert rec["decision"] == "APPROVED" and rec["result"] == "RISK_APPROVED"
    assert D(rec["equity_usdt"]) == D("160") and D(rec["risk_budget_usdt"]) == D("2.400")
    assert D(rec["sizing_steps"][-1]["q_after"]) == D(str(out["authorized_quantity_max"]))
    assert rec["checks"] == list(range(1, 15))
    p2 = proposal()
    rm(audit_store=store, monthly=Monthly(count=8)).evaluate(p2)
    rec2 = reconstruct_decision(store.by_correlation(p2["correlation_id"]))
    assert rec2["decision"] == "REJECTED" and rec2["reasons"][0]["invariant"] == "INV-010"


# ------------------------------------------------------------- AC-025-3 contrato sintético (forma IMPL-5)
def _ledger():
    return SyntheticLedger(acct(cash_usdt=D("150")), "corr-syn")


def test_synthetic_fill_equity_from_balances_and_positions():       # TC-RM-01 (SINTÉTICO)
    L = _ledger()
    L.apply(OrderFilled("op1", D("0.001"), D("55000"), D("0.055")))
    assert L.state.cash_usdt == D("94.945") and L.state.btc_total == D("0.001")
    L.apply(MarketUpdate(D("50000"), NOW))
    assert L.equity_usdt() == D("144.945")
    out = rm(L.state, monthly=Monthly(baseline=D("2898.9"))).evaluate(proposal())
    assert out["risk_calculations"]["equity_at_evaluation"] == 144.945
    assert _types(L.events) == ["ORDER_EXECUTION", "EQUITY_UPDATE"]
    assert all(e["actor"] == "SYNTHETIC_IMPL4" for e in L.events)


def test_synthetic_drawdown_includes_realized_and_unrealized():     # TC-RM-08 (SINTÉTICO)
    L = _ledger()
    L.apply(OrderFilled("op1", D("0.002"), D("55000"), D("0.11")))
    L.apply(PositionClose("op1", D("0.001"), D("50000"), D("0.05")))  # realizada
    L.apply(MarketUpdate(D("40000"), NOW))                              # no realizada
    out = rm(L.state).evaluate(proposal())  # baseline 3000 MXN
    eq_mxn = L.equity_usdt() * 20
    assert out["result"] == "RISK_REJECTED" and out["reasons"][0]["invariant"] == "INV-002"
    assert out["reasons"][0]["values"]["actual"] == pytest.approx(float((3000 - eq_mxn) / 3000 * 100))


def test_synthetic_close_net_pnl_and_realized_loss_streak():        # TC-RM-10 (SINTÉTICO, parcial)
    L = SyntheticLedger(acct(cash_usdt=D("1000")), "corr-streak")
    for i in range(3):
        L.apply(OrderFilled(f"op{i}", D("0.001"), D("55000"), D("0.055")))
        L.apply(PositionClose(f"op{i}", D("0.001"), D("54000"), D("0.054")))
    closes = [e for e in L.events if e["event_type"] == "POSITION_CLOSE"]
    assert D(closes[0]["result"]["net_pnl_usdt"]) == D("-1.109")  # 54 − 0.054 − 55.055
    assert _types(L.events).count("REALIZED_LOSS") == 3 and L.consecutive_losses() == 3


def test_synthetic_ledger_refuses_non_fixture_and_leverage():
    with pytest.raises(ValueError):
        SyntheticLedger(acct(account_source="PAPER_LEDGER"), "c")
    with pytest.raises(ValueError):
        _ledger().apply(OrderFilled("op", D("1"), D("55000"), D("0")))


# ------------------------------------------------------------- matriz TC-RM-01..16
def test_tc_rm_matrix_defines_16_classified_cases():
    text = (ROOT / "harness/verification/IMPL-4_TC-RM_matrix.md").read_text()
    rows = re.findall(r"^\| (TC-RM-\d\d) \|.*?\| (COMPLETO|SINTÉTICO|PENDIENTE FEAT-0\d\d) \|", text, re.M)
    assert [r[0] for r in rows] == [f"TC-RM-{i:02d}" for i in range(1, 17)]
