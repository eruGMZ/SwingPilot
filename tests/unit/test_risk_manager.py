"""FEAT-023 — Risk Manager determinista: validación y sizing (AC-023-1..8).

TC-PS-001..006, TC-PS de saldo insuficiente (DEC-038 Q55), TC-PARAM-002/004, TC-AC-08.
Sin red, sin LLM, sin órdenes. Cuentas FIXTURE solo con run_mode=None (pruebas).
"""
import ast
import sys
import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from swingpilot.risk import (  # noqa: E402
    AccountState, DataUnavailable, FixtureAccountProvider,
                             FixtureProviderForbidden, RiskConfig, RiskManager, select_account_provider)
from swingpilot.risk.interfaces import StateUnverifiable  # noqa: E402

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)


def acct(**kw) -> AccountState:
    base = dict(cash_usdt=D("150"), btc_total=D("0"), price_btc_usdt=D("55000"), fx_usdt_mxn=D("20"),
                fee_rate=None, step_size=D("0.00001"), min_qty=D("0.00001"), min_notional=D("5"),
                timestamp_utc=NOW, fx_timestamp_utc=NOW, account_source="FIXTURE")
    base.update(kw)
    return AccountState(**base)


def proposal(**kw) -> dict:
    p = {"proposal_id": str(uuid.uuid4()), "correlation_id": str(uuid.uuid4()), "schema_version": "1.1.0",
         "timestamp_utc": "2026-12-03T12:00:00Z", "asset": "BTC/USDT", "direction": "LONG",
         "entry_price_target": 55000, "stop_loss_price": 54000, "strategy_id": "S1", "strategy_version": "1.0.0",
         "exit_mechanism": {"type": "STOP_LOSS", "trigger_condition": "precio <= 54000",
                            "execution_method": "STOP_LOSS de mercado en Binance",
                            "failure_procedure": "STOP_ORDER_FAILED + Fail-Closed"}}
    p.update(kw)
    return p


class Locks:
    def __init__(self, locks=()):
        self.locks = list(locks)

    def active_locks(self):
        return list(self.locks)


class Ops:
    def __init__(self, open_=False, dup=False):
        self.open_, self.dup = open_, dup

    def has_open_position_or_pending_entry(self):
        return self.open_

    def has_active_identical_proposal(self, p):
        return self.dup


class Monthly:
    def __init__(self, baseline=D("3000"), count=0):
        self.baseline, self.count = baseline, count

    def monthly_baseline_mxn(self):
        return self.baseline

    def monthly_trade_count(self):
        return self.count


def rm(account=None, *, locks=(), ops=None, monthly=None, provider="fixture", **kw):
    prov = FixtureAccountProvider(account or acct()) if provider == "fixture" else provider
    return RiskManager(account_provider=prov, lock_set=Locks(locks), operation_store=ops or Ops(),
                       monthly_state=monthly or Monthly(), clock=lambda: NOW, **kw)


def rejected(out, check, invariant=None):
    assert out["result"] == "RISK_REJECTED", out
    r = out["reasons"][0]
    assert r["description"].startswith(f"check {check}:"), r
    if invariant:
        assert r["invariant"] == invariant
    return r


# ---------------------------------------------------------------- AC-023-1 equity / proveedor
def test_equity_cash_plus_market_value_usdt_and_mxn():
    out = rm(acct(cash_usdt=D("100"), btc_total=D("0.001"))).evaluate(proposal())
    assert out["result"] == "RISK_APPROVED"
    assert out["risk_calculations"]["equity_at_evaluation"] == 155.0  # 100 + 0.001×55000
    # MXN: 155 × 20 = 3100 → drawdown vs 3000 = −3.333 %
    assert out["risk_calculations"]["monthly_drawdown_at_evaluation"] == pytest.approx(-3.3333333)


def test_no_provider_is_data_unavailable_fail_closed():
    out = RiskManager(account_provider=None, lock_set=Locks(), operation_store=Ops(),
                      monthly_state=Monthly(), clock=lambda: NOW).evaluate(proposal())
    r = rejected(out, 1, "INV-012")
    assert "DATA_UNAVAILABLE" in r["description"]


class _Boom:
    def get_account_state(self):
        raise ConnectionError("sin datos")


def test_provider_error_is_fail_closed():
    rejected(rm(provider=_Boom()).evaluate(proposal()), 1, "INV-012")


def test_stale_account_is_fail_closed():
    out = rm(acct(timestamp_utc=NOW - timedelta(minutes=6))).evaluate(proposal())
    assert "vencido" in rejected(out, 1, "INV-012")["description"]


@pytest.mark.parametrize("mode", ["RESEARCH", "PAPER", "LIVE"])
def test_fixture_provider_not_selectable_in_any_run_mode(mode):
    with pytest.raises(FixtureProviderForbidden):
        select_account_provider(mode, FixtureAccountProvider(acct()))
    with pytest.raises(DataUnavailable):
        select_account_provider(mode, None)
    # y aunque se inyecte directamente, el Risk Manager con modo rechaza la cuenta FIXTURE
    rejected(rm(run_mode=mode, audit_store=_ListStore()).evaluate(proposal()), 1, "INV-012")


class _ListStore:
    def __init__(self):
        self.events = []

    def append(self, e):
        self.events.append(e)


@pytest.mark.parametrize("mode", ["RESEARCH", "PAPER", "LIVE"])
def test_run_mode_requires_audit_store(mode):  # G1: nunca una decisión sin auditoría
    with pytest.raises(ValueError, match="audit_store"):
        rm(run_mode=mode)


class _Prov:
    def __init__(self, source, state_source=None):
        self.account_source = source
        self._s = acct(account_source=state_source or source)

    def get_account_state(self):
        return self._s


@pytest.mark.parametrize("mode,source", [
    (m, s) for m in ("RESEARCH", "PAPER", "LIVE") for s in ("PAPER_LEDGER", "BINANCE")
    if not ((m, s) in {("PAPER", "PAPER_LEDGER"), ("LIVE", "BINANCE")})])
def test_mode_account_source_mismatch_rejected(mode, source):  # O1 (DEC-038 Q48)
    with pytest.raises(DataUnavailable):
        select_account_provider(mode, _Prov(source))
    out = rm(provider=_Prov(source), run_mode=mode, audit_store=_ListStore()).evaluate(proposal())
    assert "no permitida en modo" in rejected(out, 1, "INV-012")["description"]


@pytest.mark.parametrize("mode,source", [("PAPER", "PAPER_LEDGER"), ("LIVE", "BINANCE")])
def test_mode_account_source_match_accepted(mode, source):
    assert select_account_provider(mode, _Prov(source)).account_source == source
    store = _ListStore()
    out = rm(provider=_Prov(source), run_mode=mode, audit_store=store).evaluate(proposal())
    assert out["result"] == "RISK_APPROVED" and store.events[-1]["event_type"] == "TRADE_VALIDATION"


def test_provider_declaring_right_source_but_state_mismatch_rejected():
    out = rm(provider=_Prov("BINANCE", "PAPER_LEDGER"), run_mode="LIVE",
             audit_store=_ListStore()).evaluate(proposal())
    rejected(out, 1, "INV-012")


@pytest.mark.parametrize("field,value", [("cash_usdt", D("NaN")), ("price_btc_usdt", D("0")),
                                         ("fx_usdt_mxn", D("-1")), ("fee_rate", D("-0.001")),
                                         ("step_size", D("0"))])
def test_unverifiable_account_values_fail_closed(field, value):
    rejected(rm(acct(**{field: value})).evaluate(proposal()), 1, "INV-012")


# ---------------------------------------------------------------- AC-023-2 presupuesto y sizing
def test_tc_ps_001_standard_formula():
    # Equity 3000 MXN = 150 USDT × 20; budget 2.25 USDT (45 MXN)
    out = rm().evaluate(proposal())
    assert out["result"] == "RISK_APPROVED"
    rc = out["risk_calculations"]
    assert rc["risk_budget"] == 2.25
    # por unidad: 1000 + 55 + 54 + 0.001×(55000+54000)=109 → 1218; Q=2.25/1218=0.0018472.. ↓ 0.00184
    assert out["authorized_quantity_max"] == 0.00184
    assert rc["effective_risk"] == pytest.approx(0.00184 * 1218)
    assert rc["effective_risk"] <= rc["risk_budget"]
    assert out["risk_rules_version"] and out["requires_human_approval"] is True


def test_tc_ps_002_round_down_by_step_size_and_recalculate_risk():
    out = rm(acct(step_size=D("0.001"), min_qty=D("0.001"))).evaluate(proposal())
    assert out["authorized_quantity_max"] == 0.001
    assert out["risk_calculations"]["effective_risk"] == pytest.approx(1.218)


def test_tc_ps_003_min_notional_exceeds_budget_rejected_without_enlarging():
    out = rm(acct(min_notional=D("200"))).evaluate(proposal())
    r = rejected(out, 14, "INV-001")
    assert r["values"]["filter"] == "minNotional"
    assert r["values"]["required_effective_risk"] > r["values"]["risk_budget"] == 2.25


def test_tc_ps_004_and_tc_ac_08_determinism():
    a, b = rm().evaluate(proposal(proposal_id="p", correlation_id="c")), \
        rm().evaluate(proposal(proposal_id="p", correlation_id="c"))
    strip = lambda o: {k: v for k, v in o.items() if k != "authorization_id"}
    assert strip(a) == strip(b)


def test_tc_ps_005_min_rejection_records_budget_quantity_and_required():
    r = rejected(rm(acct(min_qty=D("0.01"))).evaluate(proposal()), 14, "INV-001")
    v = r["values"]
    assert v["filter"] == "minQty" and v["quantity"] == 0.00184
    assert v["required_quantity"] == 0.01 and v["required_effective_risk"] == pytest.approx(12.18)
    assert v["effective_risk"] <= v["risk_budget"]


def test_tc_ps_006_effective_risk_below_budget_after_rounding_accepted():
    out = rm(acct(step_size=D("0.0001"))).evaluate(proposal())
    rc = out["risk_calculations"]
    assert out["authorized_quantity_max"] == 0.0018 and rc["effective_risk"] < rc["risk_budget"]


def test_tc_param_004_fee_floor_applied():
    low = rm(acct(fee_rate=D("0.0005"))).evaluate(proposal())
    none = rm(acct(fee_rate=None)).evaluate(proposal())
    high = rm(acct(fee_rate=D("0.002"))).evaluate(proposal())
    assert low["authorized_quantity_max"] == none["authorized_quantity_max"] == 0.00184
    # 0.2 %: 1000 + 110 + 108 + 109 = 1327 → 2.25/1327 = 0.001695 ↓ 0.00169
    assert high["authorized_quantity_max"] == 0.00169


def test_tc_param_002_fx_older_than_5_min_fail_closed():
    out = rm(acct(fx_timestamp_utc=NOW - timedelta(minutes=5, seconds=1))).evaluate(proposal())
    assert "tipo de cambio vencido" in rejected(out, 1, "INV-012")["description"]
    assert rm(acct(fx_timestamp_utc=NOW - timedelta(minutes=5))).evaluate(proposal())["result"] == "RISK_APPROVED"


def test_budget_follows_current_equity():
    out = rm(acct(cash_usdt=D("125")), monthly=Monthly(baseline=D("2500"))).evaluate(proposal())  # 2500 MXN → 37.5 MXN
    assert out["risk_calculations"]["risk_budget"] == 1.875


# ---------------------------------------------------------------- AC-023-4 saldo insuficiente (TC-PS nuevo)
def test_tc_ps_insufficient_balance_reduces_q_rounds_down_and_recomputes():
    a = acct(cash_usdt=D("50"), btc_total=D("0.002"))  # equity 160 USDT; budget 2.4
    events = []

    class Store:
        def append(self, e):
            events.append(e)

    out = rm(a, audit_store=Store()).evaluate(proposal())
    assert out["result"] == "RISK_APPROVED"
    # sin reducción: 2.4/1218 = 0.00197 → coste 108.6 > 50; Q_saldo = ↓(50 / (55000×1.002)) = 0.00090
    assert out["authorized_quantity_max"] == 0.0009
    assert out["risk_calculations"]["effective_risk"] == pytest.approx(0.0009 * 1218)
    red = [e for e in events if e["event_type"] == "POSITION_SIZING" and e["result"]["stage"] == "BALANCE_REDUCTION"]
    assert len(red) == 1
    assert D(red[0]["result"]["effective_risk_after"]) < D(red[0]["result"]["effective_risk_before"])
    assert 0.0009 * 55000 * 1.002 <= 50  # sin apalancamiento


def test_tc_ps_insufficient_balance_below_minimums_rejected():
    out = rm(acct(cash_usdt=D("4"), btc_total=D("0.002")), monthly=Monthly(baseline=D("2280"))).evaluate(proposal())
    r = rejected(out, 14, "INV-001")
    assert r["values"]["filter"] in ("minQty", "minNotional")


# ---------------------------------------------------------------- AC-023-5 orden de las 14 verificaciones
@pytest.mark.parametrize("kw,check,inv", [
    (dict(p=dict(stop_loss_price=56000)), 4, "INV-007"),
    (dict(p=dict(stop_loss_price=55000)), 4, "INV-007"),
    (dict(ops=Ops(open_=True)), 7, "INV-003"),
    (dict(monthly=Monthly(baseline=D("3200"))), 8, "INV-002"),     # 3000 vs 3200 → 6.25 %
    (dict(monthly=Monthly(count=8)), 9, "INV-010"),
    (dict(p=dict(direction="SHORT")), 10, "INV-005"),
    (dict(p=dict(asset="ETH/USDT")), 10, "INV-004"),
    (dict(locks=["LOSS_STREAK_LOCK"]), 11, "INV-011"),
    (dict(p=dict(exit_mechanism={"type": "STOP_LOSS", "trigger_condition": "",
                                 "execution_method": "x", "failure_procedure": "y"})), 12, "INV-007"),
    (dict(ops=Ops(dup=True)), 13, "INV-003"),
])
def test_each_check_rejects_with_its_reason(kw, check, inv):
    p = proposal(**kw.pop("p", {}))
    rejected(rm(**kw).evaluate(p), check, inv)


def test_first_failing_check_wins():
    # fallan 7, 9, 10, 11 y 13: decide la 7
    out = rm(ops=Ops(open_=True, dup=True), monthly=Monthly(count=9), locks=["X"]).evaluate(
        proposal(direction="SHORT"))
    rejected(out, 7)
    out = rm(locks=["MONTHLY_DRAWDOWN_LOCK"], ops=Ops(dup=True)).evaluate(proposal(exit_mechanism={}))
    r = rejected(out, 11)
    assert out["active_locks"] == ["MONTHLY_DRAWDOWN_LOCK"] and r["invariant"] == "INV-002"


@pytest.mark.parametrize("lock,inv", [("MONTHLY_DRAWDOWN_LOCK", "INV-002"),
                                      ("MONTHLY_TRADE_LIMIT_LOCK", "INV-010"),
                                      ("LOSS_STREAK_LOCK", "INV-011"), ("OTRO_LOCK", "INV-012")])
def test_lock_invariant_mapped_from_lock_type(lock, inv):  # O2
    out = rm(locks=[lock]).evaluate(proposal())
    rejected(out, 11, inv)
    assert out["active_locks"] == [lock]


def test_drawdown_exactly_5_percent_blocks():
    # equity 150×20 = 3000; baseline 3000/0.95 → dd = 5 %
    rejected(rm(monthly=Monthly(baseline=D("3000") / D("0.95"))).evaluate(proposal()), 8, "INV-002")


# ---------------------------------------------------------------- AC-023-6 interfaces provisionales
def test_provisional_interfaces_fail_closed_never_approve():
    m = RiskManager(account_provider=FixtureAccountProvider(acct()), clock=lambda: NOW)
    r = rejected(m.evaluate(proposal()), 7, "INV-012")
    assert "FEAT-026" in r["description"]
    # con 7 resuelto, la 8 (estado mensual) sigue provisional y falla cerrada
    m = RiskManager(account_provider=FixtureAccountProvider(acct()), operation_store=Ops(), clock=lambda: NOW)
    rejected(m.evaluate(proposal()), 8, "INV-012")
    m = RiskManager(account_provider=FixtureAccountProvider(acct()), operation_store=Ops(),
                    monthly_state=Monthly(), clock=lambda: NOW)
    assert "FEAT-024" in rejected(m.evaluate(proposal()), 11, "INV-012")["description"]


class _DupBoom(Ops):
    def has_active_identical_proposal(self, p):
        raise StateUnverifiable("x")


def test_unverifiable_duplicate_check_fails_closed():
    rejected(rm(ops=_DupBoom()).evaluate(proposal()), 13, "INV-012")


# ---------------------------------------------------------------- AC-023-7 esquemas de salida
APPROVED_KEYS = {"authorization_id", "proposal_id", "correlation_id", "schema_version", "result",
                 "timestamp_utc", "authorized_instrument", "authorized_direction", "authorized_quantity_max",
                 "authorized_entry_price_max", "authorized_stop_loss_min", "risk_calculations",
                 "risk_rules_version", "requires_human_approval"}
CALC_KEYS = {"equity_at_evaluation", "risk_budget", "calculated_quantity", "effective_risk",
             "risk_percentage", "monthly_drawdown_at_evaluation", "monthly_trades_count"}
REJECTED_KEYS = {"rejection_id", "proposal_id", "correlation_id", "result", "timestamp_utc", "reasons",
                 "active_locks"}


def test_approved_conforms_to_4_2():
    p = proposal()
    out = rm(monthly=Monthly(count=3)).evaluate(p)
    assert set(out) == APPROVED_KEYS and set(out["risk_calculations"]) == CALC_KEYS
    assert out["proposal_id"] == p["proposal_id"] and out["correlation_id"] == p["correlation_id"]
    assert out["authorized_instrument"] == "BTC/USDT" and out["authorized_direction"] == "LONG"
    assert out["authorized_entry_price_max"] == 55000 and out["authorized_stop_loss_min"] == 54000
    assert out["risk_calculations"]["monthly_trades_count"] == 3
    assert out["risk_rules_version"] == "1.0.0"


def test_rejected_conforms_to_4_3_and_never_requires_review():
    out = rm(locks=["LOSS_STREAK_LOCK"]).evaluate(proposal())
    assert set(out) == REJECTED_KEYS
    r = out["reasons"][0]
    assert set(r) == {"invariant", "description", "values"} and r["invariant"].startswith("INV-")
    src = (Path(__file__).parents[2] / "src/swingpilot/risk/manager.py").read_text()
    assert "RISK_REQUIRES_REVIEW\"" not in src.replace("RISK_REQUIRES_REVIEW no se emite", "")


# ---------------------------------------------------------------- AC-023-8 Fail-Closed / determinismo
@pytest.mark.parametrize("bad", [None, {}, {"proposal_id": "x"},
                                 proposal(entry_price_target="abc"), proposal(stop_loss_price=float("nan")),
                                 proposal(entry_price_target=True)])
def test_malformed_proposal_fails_closed(bad):
    out = rm().evaluate(bad)
    assert out["result"] == "RISK_REJECTED" and out["reasons"][0]["invariant"] == "INV-012"


class _Weird(Ops):
    def has_open_position_or_pending_entry(self):
        raise ZeroDivisionError("bug")


def test_any_exception_fails_closed():
    r = rejected(rm(ops=_Weird()).evaluate(proposal()), 7, "INV-012")
    assert "FAIL_CLOSED" in r["description"]


def test_audit_failure_never_approves():
    class Broken:
        def append(self, e):
            raise OSError("disco lleno")
    out = rm(audit_store=Broken()).evaluate(proposal())
    assert out["result"] == "RISK_REJECTED" and out["reasons"][0]["invariant"] == "INV-012"


def test_risk_package_has_no_llm_network_or_float_math_imports():
    pkg = Path(__file__).parents[2] / "src/swingpilot/risk"
    forbidden = ("swingpilot.ai", "anthropic", "openai", "requests", "httpx", "urllib", "socket", "random")
    for f in pkg.glob("*.py"):
        for node in ast.walk(ast.parse(f.read_text())):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [a.name for a in node.names] + [getattr(node, "module", None) or ""]
                assert not any(n.startswith(x) for n in names for x in forbidden), (f.name, names)


def test_config_is_frozen_and_rule_constants():
    c = RiskConfig()
    assert (c.risk_fraction, c.fee_floor, c.slippage_rate, c.max_monthly_trades) == \
        (D("0.015"), D("0.001"), D("0.001"), 8)
    with pytest.raises(Exception):
        c.risk_fraction = D("0.02")
