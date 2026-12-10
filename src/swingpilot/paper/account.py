"""Cuenta de Paper (FEAT-029; AC-029-5 y 6; DEC-038 Q48–Q50).

Capital inicial de 3,000 MXN convertido a USDT una sola vez, persistido junto con su evento
de auditoría en el almacén del simulador y publicado en el registro de auditoría. Mientras
el evento no esté publicado, la cuenta no entrega estado (Fail-Closed).
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import ROUND_FLOOR, Decimal
from pathlib import Path
from typing import Callable

from swingpilot.audit.event_store import RiskAuditStore
from swingpilot.paper.exchange import SimulatedExchange
from swingpilot.paper.market import MarketPort, read_filters, read_fx, read_price
from swingpilot.risk.account import AccountState, DataUnavailable, select_account_provider
from swingpilot.risk.audit import make_event
from swingpilot.risk.manager import RiskConfig, RiskManager

INITIAL_CAPITAL_MXN = Decimal("3000")        # REQ-G-010, DEC-038 Q49
USDT_PRECISION = Decimal("0.00000001")       # redondeo hacia abajo
INIT_CORRELATION_ID = "paper-account-initialization"
ACCOUNT_SOURCE = "PAPER_LEDGER"


def initialize_paper_account(exchange: SimulatedExchange, market: MarketPort,
                             audit_store: RiskAuditStore,
                             clock: Callable[[], datetime] | None = None) -> dict:
    """Idempotente. Devuelve el evento de auditoría de la conversión (única)."""
    event = exchange.initial_record()
    if event is None:
        clock = clock or (lambda: datetime.now(timezone.utc))
        fx = read_fx(market, clock)
        now = clock()
        usdt = (INITIAL_CAPITAL_MXN / fx.value).quantize(USDT_PRECISION, rounding=ROUND_FLOOR)
        new = make_event(
            event_type="EQUITY_UPDATE", correlation_id=INIT_CORRELATION_ID, causation_id=None,
            timestamp_utc=now.astimezone(timezone.utc).isoformat(),
            inputs={"initial_capital_mxn": INITIAL_CAPITAL_MXN, "fx_usdt_mxn": fx.value,
                    "fx_timestamp_utc": fx.timestamp_utc.isoformat()},
            formula="USDT_inicial = ↓1e-8(3000 MXN / FX_USDT/MXN)",
            result={"initial_capital_usdt": usdt}, state_before=[], state_after=[],
            account_source=ACCOUNT_SOURCE, reason="capital inicial de Paper",
            actor="PAPER_ACCOUNT")
        exchange.initialize(usdt, new)
        event = exchange.initial_record()
    if not _published(audit_store, event):
        audit_store.append(event)
    return event


def ensure_paper_account(exchange: SimulatedExchange, market: MarketPort,
                         audit_store: RiskAuditStore,
                         clock: Callable[[], datetime] | None = None) -> dict:
    """Inicialización de arranque (FEAT-044 AC-044-7). Nunca recrea una cuenta: si la auditoría ya tiene
    la inicialización y el simulador no tiene registro, se rechaza (Fail-Closed)."""
    if exchange.initial_record() is None and audit_store.by_correlation(INIT_CORRELATION_ID):
        raise DataUnavailable("cuenta de Paper auditada pero ausente en el simulador: no se recrea")
    return initialize_paper_account(exchange, market, audit_store, clock)


def _published(audit_store: RiskAuditStore, event: dict) -> bool:
    return any(e["audit_event_id"] == event["audit_event_id"]
               for e in audit_store.by_correlation(INIT_CORRELATION_ID))


class PaperAccountProvider:
    """`AccountStateProvider` sobre el estado simulado y el puerto de mercado."""

    account_source = ACCOUNT_SOURCE

    def __init__(self, exchange: SimulatedExchange, market: MarketPort, audit_store: RiskAuditStore,
                 clock: Callable[[], datetime] | None = None):
        self._exchange = exchange
        self._market = market
        self._audit = audit_store
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    def get_account_state(self) -> AccountState:
        try:
            event = self._exchange.initial_record()
            if event is None or not _published(self._audit, event):
                raise DataUnavailable("cuenta de Paper no inicializada o sin auditar")
            balances = self._exchange.balances()
        except DataUnavailable:
            raise
        except Exception as exc:
            raise DataUnavailable(f"saldos no disponibles: {exc}") from exc
        price = read_price(self._market, self._clock)
        fx = read_fx(self._market, self._clock)
        f = read_filters(self._market, self._clock)
        return AccountState(
            cash_usdt=balances.usdt_free, btc_total=balances.btc_total,
            price_btc_usdt=price.value, fx_usdt_mxn=fx.value, fee_rate=None,
            step_size=f.step_size, min_qty=f.min_qty, min_notional=f.min_notional,
            timestamp_utc=balances.timestamp_utc, fx_timestamp_utc=fx.timestamp_utc,
            account_source=ACCOUNT_SOURCE)


def build_paper_risk_manager(exchange: SimulatedExchange, market: MarketPort,
                             audit_store: RiskAuditStore, *,
                             clock: Callable[[], datetime] | None = None,
                             config: RiskConfig | None = None, **risk_kwargs) -> RiskManager:
    """Composición de PAPER (obligación de FEAT-023): siempre run_mode, audit_store y
    fuente de cuenta PAPER_LEDGER. El sizing usa la configuración del exchange: otra distinta
    se rechaza, para que sizing y rellenos no diverjan."""
    if config is not None and config != exchange.config:
        raise ValueError("PAPER: la configuración de riesgo difiere de la del exchange")
    if audit_store is None:
        raise ValueError("PAPER: audit_store obligatorio")
    provider = select_account_provider(
        "PAPER", PaperAccountProvider(exchange, market, audit_store, clock))
    return RiskManager(account_provider=provider, audit_store=audit_store, run_mode="PAPER",
                       clock=clock, config=exchange.config, **risk_kwargs)
