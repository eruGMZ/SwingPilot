"""Interfaces de estado que el Risk Manager lee para las verificaciones 7, 8, 9, 11 y 13
(data_flow.md §1 FASE 5; DEC-038). Las implementaciones reales llegan con FEAT-024
(bloqueos y estado mensual) y FEAT-026 (almacén de operaciones). Las provisionales de
este módulo fallan cerradas: nunca permiten aprobar (AC-023-6, INV-012).
"""
from __future__ import annotations

from decimal import Decimal
from typing import Protocol


class StateUnverifiable(RuntimeError):
    """El estado no puede verificarse; el llamador aplica Fail-Closed."""


class LockSet(Protocol):
    def active_locks(self) -> list[str]: ...


class OperationStore(Protocol):
    def has_open_position_or_pending_entry(self) -> bool: ...
    def has_active_identical_proposal(self, proposal: dict) -> bool: ...


class MonthlyState(Protocol):
    def monthly_baseline_mxn(self) -> Decimal: ...
    def monthly_trade_count(self) -> int: ...


class ProvisionalLockSet:
    """Hasta FEAT-024: el estado de bloqueos es desconocido → Fail-Closed."""

    def active_locks(self) -> list[str]:
        raise StateUnverifiable("conjunto de bloqueos no disponible (pendiente FEAT-024)")


class ProvisionalOperationStore:
    """Hasta FEAT-026: el estado de posiciones/operaciones es desconocido → Fail-Closed."""

    def has_open_position_or_pending_entry(self) -> bool:
        raise StateUnverifiable("almacén de operaciones no disponible (pendiente FEAT-026)")

    def has_active_identical_proposal(self, proposal: dict) -> bool:
        raise StateUnverifiable("almacén de operaciones no disponible (pendiente FEAT-026)")


class ProvisionalMonthlyState:
    """Hasta FEAT-024: referencia mensual y contador desconocidos → Fail-Closed."""

    def monthly_baseline_mxn(self) -> Decimal:
        raise StateUnverifiable("referencia mensual no disponible (pendiente FEAT-024)")

    def monthly_trade_count(self) -> int:
        raise StateUnverifiable("contador mensual no disponible (pendiente FEAT-024)")
