"""Estado de la cuenta consumido por el Risk Manager (DEC-038 Q48; REQ-G-012).

IMPL-4 consume la cuenta por la interfaz `AccountStateProvider`; la cuenta virtual
de Paper la implementa IMPL-5 y Live la lee de Binance. Un proveedor de fixtures
existe solo para pruebas y no puede seleccionarse en ningún modo de ejecución
(guarda de modo). Sin proveedor o con datos no verificables → DATA_UNAVAILABLE
(Fail-Closed, INV-012); nunca un valor por defecto.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Protocol

from swingpilot.security.startup import MODES

ACCOUNT_SOURCES = ("PAPER_LEDGER", "BINANCE", "FIXTURE")
FIXTURE_SOURCE = "FIXTURE"
# Modo → única fuente de cuenta admitida (DEC-038 Q48). RESEARCH no dimensiona entradas
# (el backtest no usa el Risk Manager): ninguna fuente → Fail-Closed.
MODE_ACCOUNT_SOURCE = {"PAPER": "PAPER_LEDGER", "LIVE": "BINANCE", "RESEARCH": None}


class DataUnavailable(RuntimeError):
    """Dato de cuenta ausente, vencido o no verificable (DATA_UNAVAILABLE)."""


class FixtureProviderForbidden(RuntimeError):
    """Se intentó usar el proveedor de fixtures en un modo de ejecución."""


@dataclass(frozen=True)
class AccountState:
    cash_usdt: Decimal            # USDT disponible atribuible a SwingPilot
    btc_total: Decimal            # BTC total (libre + bloqueado), sin duplicar
    price_btc_usdt: Decimal       # precio de valoración
    fx_usdt_mxn: Decimal          # tipo de cambio USDT/MXN
    fee_rate: Decimal | None      # comisión por lado informada por la cuenta; None = no informa
    step_size: Decimal
    min_qty: Decimal
    min_notional: Decimal         # USDT
    timestamp_utc: datetime       # instante de los saldos (aware, UTC)
    fx_timestamp_utc: datetime    # instante del tipo de cambio (aware, UTC)
    account_source: str           # PAPER_LEDGER | BINANCE | FIXTURE


class AccountStateProvider(Protocol):
    account_source: str  # fuente declarada; se verifica contra el modo y contra cada AccountState

    def get_account_state(self) -> AccountState: ...


class FixtureAccountProvider:
    """Solo pruebas. Devuelve un AccountState fijo con account_source=FIXTURE."""

    def __init__(self, state: AccountState):
        if state.account_source != FIXTURE_SOURCE:
            raise ValueError("FixtureAccountProvider exige account_source=FIXTURE")
        self._state = state
        self.account_source = FIXTURE_SOURCE

    def get_account_state(self) -> AccountState:
        return self._state


def select_account_provider(run_mode: str, provider: AccountStateProvider | None) -> AccountStateProvider:
    """Guarda de modo: en cualquier modo de ejecución (RESEARCH, PAPER, LIVE) se
    rechaza el proveedor de fixtures y la ausencia de proveedor."""
    if run_mode not in MODES:
        raise ValueError(f"modo de ejecución desconocido: {run_mode!r}")
    if provider is None:
        raise DataUnavailable("sin proveedor de AccountState")
    if isinstance(provider, FixtureAccountProvider):
        raise FixtureProviderForbidden(f"proveedor de fixtures no seleccionable en modo {run_mode}")
    expected = MODE_ACCOUNT_SOURCE[run_mode]
    if expected is None:
        raise DataUnavailable(f"modo {run_mode}: ningún proveedor de cuenta admitido para sizing")
    src = getattr(provider, "account_source", None)
    if src != expected:
        raise DataUnavailable(f"modo {run_mode} exige account_source={expected}, proveedor declara {src!r}")
    return provider
