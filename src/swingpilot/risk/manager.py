"""Risk Manager determinista — validación y sizing (FEAT-023; FASE 5 de data_flow.md §1).

- Aritmética decimal (`decimal.Decimal`), sin LLM, sin red, sin estado implícito: todo
  el estado se lee de interfaces inyectadas y el reloj se inyecta (TC-AC-08).
- Las 14 verificaciones en el orden del contrato; la primera que falla determina
  RISK_REJECTED con su motivo (AC-023-5).
- Cualquier excepción o dato no verificable → Fail-Closed (INV-012): RISK_REJECTED con
  invariante INV-012 y decisión de auditoría BLOCKED. RISK_REQUIRES_REVIEW no se emite
  (DEC-038 Q52, CONF-012).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, localcontext
from typing import Callable

from swingpilot.risk.account import (ACCOUNT_SOURCES, MODE_ACCOUNT_SOURCE, AccountState,
                                     AccountStateProvider)
from swingpilot.risk.audit import RISK_RULES_VERSION, make_event
from swingpilot.risk.interfaces import (LockSet, MonthlyState, OperationStore, ProvisionalLockSet,
                                        ProvisionalMonthlyState, ProvisionalOperationStore)
from swingpilot.security.startup import MODES

_EXIT_TYPES = ("STOP_LOSS", "TRAILING_STOP", "TARGET_PRICE")
_EXIT_FIELDS = ("type", "trigger_condition", "execution_method", "failure_procedure")
_LOCK_INVARIANT = {"MONTHLY_DRAWDOWN_LOCK": "INV-002", "MONTHLY_TRADE_LIMIT_LOCK": "INV-010",
                   "LOSS_STREAK_LOCK": "INV-011", "DATA_UNAVAILABLE": "INV-012", "EXCHANGE_DESYNC": "INV-012",
                   "MANUAL_REVIEW": "INV-012", "SAFE_MODE": "INV-012"}
# El primer bloqueo activo fija el invariante; bloqueo desconocido → INV-012 (REQ-G-029, 037 regla 3, 038).
_PROPOSAL_FIELDS = ("proposal_id", "correlation_id", "schema_version", "timestamp_utc", "asset",
                    "direction", "entry_price_target", "stop_loss_price", "strategy_id",
                    "strategy_version", "exit_mechanism")


@dataclass(frozen=True)
class RiskConfig:
    risk_fraction: Decimal = Decimal("0.015")        # INV-001, REQ-G-013
    fee_floor: Decimal = Decimal("0.001")            # 0.10 % por lado (DEC-038 Q50, REQ-G-P03)
    slippage_rate: Decimal = Decimal("0.001")        # 0.10 % (REQ-G-P04)
    fixed_costs_usdt: Decimal = Decimal("0")         # FixedCosts (RISK_POLICY); sin otros costes configurados
    max_monthly_drawdown_pct: Decimal = Decimal("5")  # INV-002
    max_monthly_trades: int = 8                       # INV-010
    fx_max_age: timedelta = timedelta(minutes=5)      # REQ-G-P02
    account_max_age: timedelta = timedelta(minutes=5)  # ver nota del informe (P19)


def effective_fee_rate(account_fee: Decimal | None, config: RiskConfig) -> Decimal:
    """Comisión por lado = max(cuenta o ausente, 0.10 %) (DEC-038 Q50). Única fuente para
    el sizing y para el exchange simulado."""
    return max(account_fee if account_fee is not None else Decimal("0"), config.fee_floor)


class _Reject(Exception):
    def __init__(self, check: int, invariant: str, description: str, values: dict | None = None,
                 fail_closed: bool = False):
        super().__init__(description)
        self.check, self.invariant, self.description = check, invariant, description
        self.values = values or {}
        self.fail_closed = fail_closed


def _dec(v, name: str) -> Decimal:
    if isinstance(v, bool) or not isinstance(v, (int, float, str, Decimal)):
        raise _Reject(0, "INV-012", f"FAIL_CLOSED: {name} no numérico", fail_closed=True)
    d = Decimal(str(v))
    if not d.is_finite():
        raise _Reject(0, "INV-012", f"FAIL_CLOSED: {name} no finito", fail_closed=True)
    return d


def _floor_step(q: Decimal, step: Decimal) -> Decimal:
    return (q / step).to_integral_value(rounding=ROUND_FLOOR) * step


def _ceil_step(q: Decimal, step: Decimal) -> Decimal:
    return (q / step).to_integral_value(rounding=ROUND_CEILING) * step


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _f(d: Decimal) -> float:
    return float(d)


def _check_account(account_provider, now: datetime | Callable[[], datetime], run_mode: str | None,
                   config: "RiskConfig") -> AccountState:
    """Carga y valida el AccountState. Lanza _Reject en cualquier problema (reutilizable en producción)."""
    if account_provider is None:
        raise _Reject(1, "INV-012", "FAIL_CLOSED: DATA_UNAVAILABLE: sin proveedor de AccountState",
                      fail_closed=True)
    try:
        a = account_provider.get_account_state()
    except Exception as exc:
        raise _Reject(1, "INV-012", f"FAIL_CLOSED: DATA_UNAVAILABLE: {exc}", fail_closed=True)
    if not isinstance(a, AccountState) or a.account_source not in ACCOUNT_SOURCES:
        raise _Reject(1, "INV-012", "FAIL_CLOSED: DATA_UNAVAILABLE: AccountState no verificable",
                      fail_closed=True)
    if run_mode is not None and a.account_source != MODE_ACCOUNT_SOURCE[run_mode]:
        raise _Reject(1, "INV-012", f"FAIL_CLOSED: cuenta {a.account_source} no permitida en modo "
                      f"{run_mode} (exige {MODE_ACCOUNT_SOURCE[run_mode]})", fail_closed=True)
    for name in ("cash_usdt", "btc_total", "price_btc_usdt", "fx_usdt_mxn", "step_size",
                 "min_qty", "min_notional"):
        v = getattr(a, name)
        if not isinstance(v, Decimal) or not v.is_finite() or v < 0:
            raise _Reject(1, "INV-012", f"FAIL_CLOSED: DATA_UNAVAILABLE: {name} no verificable",
                          fail_closed=True)
    if a.price_btc_usdt <= 0 or a.fx_usdt_mxn <= 0 or a.step_size <= 0:
        raise _Reject(1, "INV-012", "FAIL_CLOSED: DATA_UNAVAILABLE: precio, FX o stepSize no positivo",
                      fail_closed=True)
    if a.fee_rate is not None and (not isinstance(a.fee_rate, Decimal) or not a.fee_rate.is_finite()
                                   or a.fee_rate < 0):
        raise _Reject(1, "INV-012", "FAIL_CLOSED: comisión de la cuenta no verificable", fail_closed=True)
    if callable(now):   # la frescura se mide contra un reloj leído DESPUÉS de leer la cuenta
        now = now()
    for name, ts, max_age in (("saldos", a.timestamp_utc, config.account_max_age),
                               ("tipo de cambio", a.fx_timestamp_utc, config.fx_max_age)):
        if not isinstance(ts, datetime) or ts.tzinfo is None:
            raise _Reject(1, "INV-012", f"FAIL_CLOSED: DATA_UNAVAILABLE: marca de tiempo de {name} inválida",
                          fail_closed=True)
        age = now - ts
        if age > max_age or age < timedelta(0):
            raise _Reject(1, "INV-012", f"FAIL_CLOSED: DATA_UNAVAILABLE: {name} vencido",
                          {"limit": max_age.total_seconds(), "actual": age.total_seconds()},
                          fail_closed=True)
    return a


class RiskManager:
    def __init__(self, *, account_provider: AccountStateProvider | None,
                 lock_set: LockSet | None = None, operation_store: OperationStore | None = None,
                 monthly_state: MonthlyState | None = None, audit_store=None,
                 clock: Callable[[], datetime] | None = None, run_mode: str | None = None,
                 config: RiskConfig = RiskConfig()):
        """`run_mode` None solo en pruebas unitarias; en RESEARCH/PAPER/LIVE una cuenta
        con account_source=FIXTURE se rechaza (guarda de modo, DEC-038 Q48)."""
        if run_mode is not None and run_mode not in MODES:
            raise ValueError(f"modo de ejecución desconocido: {run_mode!r}")
        if run_mode is not None and audit_store is None:  # sin auditoría no hay decisión (G1)
            raise ValueError(f"modo {run_mode}: audit_store obligatorio")
        self._account = account_provider
        self._locks = lock_set or ProvisionalLockSet()
        self._ops = operation_store or ProvisionalOperationStore()
        self._monthly = monthly_state or ProvisionalMonthlyState()
        self._audit = audit_store
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._mode = run_mode
        self._cfg = config

    # ------------------------------------------------------------------ API
    def evaluate(self, proposal: dict, *, operation_id: str | None = None,
                 cause_event_id: str | None = None) -> dict:
        """`operation_id`: operación de REQ-G-037 a la que pertenece la evaluación (FEAT-026);
        se registra en todos los eventos §6 de esta decisión.
        `cause_event_id`: `message_id` del TRADE_PROPOSAL, causa del primer registro §6; sin él, `proposal_id`."""
        now = self._clock()
        ctx = _Ctx(proposal, _iso(now))
        ctx.operation_id = operation_id
        ctx.cause_event_id = cause_event_id
        try:
            out = self._run(proposal, now, ctx)
        except _Reject as r:
            out = self._rejected(ctx, r)
        except Exception as exc:  # Fail-Closed (INV-012, AC-023-8)
            out = self._rejected(ctx, _Reject(ctx.current_check, "INV-012",
                                              f"FAIL_CLOSED: excepción {type(exc).__name__}: {exc}",
                                              fail_closed=True))
        try:
            self._persist(ctx)
        except Exception as exc:  # sin auditoría no hay aprobación
            if out["result"] == "RISK_APPROVED":
                ctx.events = [e for e in ctx.events if e["event_type"] != "TRADE_VALIDATION"]
                out = self._rejected(ctx, _Reject(16, "INV-012",
                                                  f"FAIL_CLOSED: auditoría no registrable: {exc}",
                                                  fail_closed=True))
                try:
                    self._persist(ctx, only_last=True)
                except Exception:
                    pass
        return out

    # ------------------------------------------------------------ pipeline
    def _run(self, p: dict, now: datetime, ctx: "_Ctx") -> dict:
        cfg = self._cfg
        ctx.state = self._state_snapshot()
        if not isinstance(p, dict) or any(k not in p for k in _PROPOSAL_FIELDS):
            raise _Reject(0, "INV-012", "FAIL_CLOSED: TRADE_PROPOSAL no conforme a §4.1", fail_closed=True)
        pe = _dec(p["entry_price_target"], "entry_price_target")
        ps = _dec(p["stop_loss_price"], "stop_loss_price")

        # 1. Capital disponible (cuenta reconciliada, fresca y verificable)
        ctx.current_check = 1
        acct = self._load_account()
        ctx.account_source = acct.account_source
        if acct.cash_usdt <= 0:
            raise _Reject(1, "INV-012", "sin capital disponible", {"limit": 0, "actual": _f(acct.cash_usdt)})

        # 2. Equity = Cash + MarketValue (USDT y MXN)
        ctx.current_check = 2
        market_value = acct.btc_total * acct.price_btc_usdt
        equity = acct.cash_usdt + market_value
        equity_mxn = equity * acct.fx_usdt_mxn
        if equity <= 0:
            raise _Reject(2, "INV-012", "FAIL_CLOSED: equity no positivo", fail_closed=True)
        ctx.equity = equity
        ctx.add("EQUITY_UPDATE",
                {"cash_usdt": acct.cash_usdt, "btc_total": acct.btc_total,
                 "price_btc_usdt": acct.price_btc_usdt, "fx_usdt_mxn": acct.fx_usdt_mxn,
                 "account_timestamp_utc": _iso(acct.timestamp_utc),
                 "fx_timestamp_utc": _iso(acct.fx_timestamp_utc)},
                "Equity_USDT = USDT_disponible + BTC_total × Precio_BTC; Equity_MXN = Equity_USDT × FX_USDT/MXN",
                {"market_value_usdt": market_value, "equity_usdt": equity, "equity_mxn": equity_mxn})

        # 3. RiskBudget = Equity × 0.015
        ctx.current_check = 3
        budget = equity * cfg.risk_fraction
        ctx.budget = budget
        ctx.add("RISK_BUDGET_CALCULATION", {"equity_usdt": equity, "risk_fraction": cfg.risk_fraction,
                                            "fx_usdt_mxn": acct.fx_usdt_mxn},
                "RiskBudget = Equity × 0.015",
                {"risk_budget_usdt": budget, "risk_budget_mxn": budget * acct.fx_usdt_mxn})

        # 4. Position sizing Q (con comisión, slippage, stepSize y saldo)
        ctx.current_check = 4
        fee = effective_fee_rate(acct.fee_rate, cfg)
        if pe <= 0 or ps <= 0 or pe <= ps:
            raise _Reject(4, "INV-007", "stop no válido: RiskEffective incalculable (P_e debe ser > P_s > 0)",
                          {"limit": _f(pe), "actual": _f(ps)})
        ce, cs = fee * pe, fee * ps
        slip = cfg.slippage_rate * pe + cfg.slippage_rate * ps
        per_unit = (pe - ps) + ce + cs + slip
        available = budget - cfg.fixed_costs_usdt
        if available <= 0:
            raise _Reject(4, "INV-001", "presupuesto no cubre los costes fijos",
                          {"limit": _f(budget), "actual": _f(cfg.fixed_costs_usdt)})

        def risk_of(q: Decimal) -> Decimal:
            return q * per_unit + cfg.fixed_costs_usdt

        with localcontext() as lc:
            lc.prec = 34
            q_raw = available / per_unit
        q = _floor_step(q_raw, acct.step_size)
        sizing_inputs = {"P_e": pe, "P_s": ps, "fee_rate_account": acct.fee_rate, "fee_rate_used": fee,
                         "slippage_rate": cfg.slippage_rate, "C_e": ce, "C_s": cs, "S": slip,
                         "fixed_costs_usdt": cfg.fixed_costs_usdt, "risk_budget_usdt": budget,
                         "step_size": acct.step_size}
        ctx.add("POSITION_SIZING", sizing_inputs,
                "Q = (RiskBudget − FixedCosts) / ((P_e − P_s) + C_e + C_s + S); C_e = fee×P_e; "
                "C_s = fee×P_s; S = slip×(P_e + P_s); fee = max(cuenta, 0.10 %); Q ↓ stepSize",
                {"stage": "INITIAL", "q_raw": q_raw, "q_rounded": q, "effective_risk": risk_of(q)},
                position_size=q, effective_risk=risk_of(q))
        unit_cost = pe * (1 + fee + cfg.slippage_rate)  # spot sin apalancamiento (INV-004)
        if q * unit_cost > acct.cash_usdt:
            q_prev = q
            q = min(q, _floor_step(acct.cash_usdt / unit_cost, acct.step_size))
            ctx.add("POSITION_SIZING", {"q_before": q_prev, "cash_usdt": acct.cash_usdt,
                                        "unit_cost_usdt": unit_cost, "step_size": acct.step_size},
                    "Q_saldo = ↓stepSize(USDT_disponible / (P_e × (1 + fee + slip))); Q = min(Q, Q_saldo); "
                    "RiskEffective = Q × ((P_e − P_s) + C_e + C_s + S) + FixedCosts",
                    {"stage": "BALANCE_REDUCTION", "q_after": q, "effective_risk_before": risk_of(q_prev),
                     "effective_risk_after": risk_of(q)},
                    reason="saldo insuficiente: Q reducido (DEC-038 Q55)",
                    position_size=q, effective_risk=risk_of(q))
        eff = risk_of(q)
        ctx.q, ctx.eff = q, eff

        # 5. RiskEffective ≤ RiskBudget
        ctx.current_check = 5
        if eff > budget:
            raise _Reject(5, "INV-001", "RiskEffective excede RiskBudget", {"limit": _f(budget), "actual": _f(eff)})

        # 6. Stop-loss válido y verificable (Long: 0 < P_s < P_e)
        ctx.current_check = 6
        if not (Decimal("0") < ps < pe):
            raise _Reject(6, "INV-007", "stop-loss no válido para Long", {"limit": _f(pe), "actual": _f(ps)})

        # 7. Sin posición abierta ni entrada pendiente (interfaz; provisional falla cerrada)
        ctx.current_check = 7
        if self._ops.has_open_position_or_pending_entry():
            raise _Reject(7, "INV-003", "existe una posición abierta o una entrada pendiente",
                          {"limit": 0, "actual": 1})

        # 8. MonthlyDrawdown < 5 %
        ctx.current_check = 8
        baseline = Decimal(str(self._monthly.monthly_baseline_mxn()))
        if not baseline.is_finite() or baseline <= 0:
            raise _Reject(8, "INV-012", "FAIL_CLOSED: referencia mensual no verificable", fail_closed=True)
        dd = (baseline - equity_mxn) / baseline * 100
        ctx.drawdown = dd
        ctx.add("DRAWDOWN_UPDATE", {"monthly_baseline_mxn": baseline, "current_equity_mxn": equity_mxn},
                "MonthlyDrawdown = (MonthlyBaseline − CurrentEquity) / MonthlyBaseline × 100",
                {"monthly_drawdown_pct": dd, "limit_pct": cfg.max_monthly_drawdown_pct})
        if dd >= cfg.max_monthly_drawdown_pct:
            raise _Reject(8, "INV-002", "drawdown mensual alcanzó el límite",
                          {"limit": _f(cfg.max_monthly_drawdown_pct), "actual": _f(dd)})

        # 9. MonthlyTradeCount < 8
        ctx.current_check = 9
        count = self._monthly.monthly_trade_count()
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise _Reject(9, "INV-012", "FAIL_CLOSED: contador mensual no verificable", fail_closed=True)
        ctx.trades = count
        if count >= cfg.max_monthly_trades:
            raise _Reject(9, "INV-010", "límite mensual de operaciones alcanzado",
                          {"limit": cfg.max_monthly_trades, "actual": count})

        # 10. Instrumento BTC/USDT y dirección LONG
        ctx.current_check = 10
        if p["asset"] != "BTC/USDT":
            raise _Reject(10, "INV-004", "instrumento no permitido", {"limit": "BTC/USDT", "actual": p["asset"]})
        if p["direction"] != "LONG":
            raise _Reject(10, "INV-005", "dirección no permitida (long-only)",
                          {"limit": "LONG", "actual": p["direction"]})

        # 11. Sin bloqueos activos (interfaz; provisional falla cerrada)
        ctx.current_check = 11
        locks = self._locks.active_locks()
        if not isinstance(locks, list):
            raise _Reject(11, "INV-012", "FAIL_CLOSED: conjunto de bloqueos no verificable", fail_closed=True)
        ctx.locks = list(locks)
        if locks:
            raise _Reject(11, _LOCK_INVARIANT.get(locks[0], "INV-012"), f"bloqueos activos: {', '.join(locks)}",
                          {"limit": 0, "actual": len(locks)})

        # 12. Mecanismo de salida verificable
        ctx.current_check = 12
        em = p["exit_mechanism"]
        if (not isinstance(em, dict) or em.get("type") not in _EXIT_TYPES
                or any(not isinstance(em.get(k), str) or not em.get(k).strip() for k in _EXIT_FIELDS)):
            raise _Reject(12, "INV-007", "mecanismo de salida no verificable")

        # 13. Duplicidad (interfaz; provisional falla cerrada)
        ctx.current_check = 13
        if self._ops.has_active_identical_proposal(p):
            raise _Reject(13, "INV-003", "ya existe una propuesta idéntica activa")

        # 14. Consistencia de cantidad (stepSize, minQty, minNotional); nunca ampliar Q
        ctx.current_check = 14
        notional = q * pe
        failed = None
        if q <= 0 or q < acct.min_qty:
            failed = "minQty"
        elif notional < acct.min_notional:
            failed = "minNotional"
        elif _floor_step(q, acct.step_size) != q:
            failed = "stepSize"
        if failed:
            req_q = max(acct.min_qty, _ceil_step(acct.min_notional / pe, acct.step_size), acct.step_size)
            raise _Reject(14, "INV-001", f"{failed} no alcanzado; no se amplía Q (REQ-G-015)", {
                "limit": _f(acct.min_qty if failed == "minQty" else acct.min_notional),
                "actual": _f(q if failed == "minQty" else notional),
                "filter": failed, "risk_budget": _f(budget), "quantity": _f(q), "effective_risk": _f(eff),
                "required_quantity": _f(req_q), "required_effective_risk": _f(risk_of(req_q))})

        risk_pct = eff / equity * 100
        approved = {
            "authorization_id": str(uuid.uuid4()), "proposal_id": p["proposal_id"],
            "correlation_id": p["correlation_id"], "schema_version": "1.0.0", "result": "RISK_APPROVED",
            "timestamp_utc": ctx.ts, "authorized_instrument": "BTC/USDT", "authorized_direction": "LONG",
            "authorized_quantity_max": _f(q), "authorized_entry_price_max": _f(pe),
            "authorized_stop_loss_min": _f(ps),
            "risk_calculations": {
                "equity_at_evaluation": _f(equity), "risk_budget": _f(budget), "calculated_quantity": _f(q),
                "effective_risk": _f(eff), "risk_percentage": _f(risk_pct),
                "monthly_drawdown_at_evaluation": _f(dd), "monthly_trades_count": count},
            "risk_rules_version": RISK_RULES_VERSION, "requires_human_approval": True,
        }
        ctx.add("TRADE_VALIDATION", {"proposal": p},
                "14 verificaciones secuenciales FASE 5 (data_flow.md §1)",
                {"result": "RISK_APPROVED", "checks": list(range(1, 15)), "reasons": [],
                 "quantity": q, "effective_risk": eff, "risk_percentage": risk_pct, "output": approved},
                decision="APPROVED", reason="todas las verificaciones superadas", position_size=q,
                effective_risk=eff)
        return approved

    # ------------------------------------------------------------- helpers
    def _load_account(self) -> AccountState:
        return _check_account(self._account, self._clock, self._mode, self._cfg)

    def _state_snapshot(self) -> list[str]:
        try:
            locks = self._locks.active_locks()
            return list(locks) if locks else ["NORMAL"]
        except Exception:
            return ["STATE_UNKNOWN"]

    def _rejected(self, ctx: "_Ctx", r: _Reject) -> dict:
        p = ctx.proposal if isinstance(ctx.proposal, dict) else {}
        reason = {"invariant": r.invariant, "description": f"check {r.check}: {r.description}",
                  "values": r.values or {"limit": None, "actual": None}}
        out = {"rejection_id": str(uuid.uuid4()), "proposal_id": p.get("proposal_id"),
               "correlation_id": ctx.correlation_id, "result": "RISK_REJECTED", "timestamp_utc": ctx.ts,
               "reasons": [reason], "active_locks": list(ctx.locks)}
        ctx.add("TRADE_REJECTION", {"proposal": p},
                "14 verificaciones secuenciales FASE 5; la primera que falla determina el rechazo",
                {"result": "RISK_REJECTED", "failed_check": r.check, "fail_closed": r.fail_closed,
                 "checks": list(range(1, r.check + 1)) if r.check else [], "reasons": [reason], "output": out},
                decision="BLOCKED" if r.fail_closed else "REJECTED", reason=reason["description"],
                position_size=ctx.q, effective_risk=ctx.eff)
        return out

    def _persist(self, ctx: "_Ctx", only_last: bool = False) -> None:
        if self._audit is None:
            return
        for e in (ctx.events[-1:] if only_last else ctx.events):
            self._audit.append(e)


class _Ctx:
    def __init__(self, proposal, ts: str):
        self.proposal = proposal
        self.ts = ts
        cid = proposal.get("correlation_id") if isinstance(proposal, dict) else None
        self.correlation_id = cid if isinstance(cid, str) and cid else str(uuid.uuid4())
        self.events: list[dict] = []
        self.state: list[str] = ["STATE_UNKNOWN"]
        self.account_source: str | None = None
        self.equity = self.budget = self.q = self.eff = self.drawdown = None
        self.trades = None
        self.locks: list[str] = []
        self.current_check = 0
        self.operation_id: str | None = None
        self.cause_event_id: str | None = None

    def add(self, event_type: str, inputs: dict, formula: str, result: dict, *, decision=None,
            reason: str = "", position_size=None, effective_risk=None) -> None:
        pid = self.proposal.get("proposal_id") if isinstance(self.proposal, dict) else None
        causation = self.events[-1]["audit_event_id"] if self.events else (self.cause_event_id or pid)
        self.events.append(make_event(
            event_type=event_type, correlation_id=self.correlation_id, causation_id=causation,
            timestamp_utc=self.ts, inputs=inputs, formula=formula, result=result,
            state_before=self.state, state_after=self.state, account_source=self.account_source,
            operation_id=self.operation_id, decision=decision, reason=reason, equity=self.equity,
            risk_budget=self.budget, effective_risk=effective_risk, position_size=position_size))
