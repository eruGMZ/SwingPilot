"""Reconciliación y recuperación (FEAT-035; REQ-G-032, 038, P19, P26; DEC-039, DEC-040 A1, DEC-049).

Concurrencia: toda acción de protección y venta (ProtectionEngine._guarded) se serializa con un
RLock propio, y los puntos de entrada de esta clase toman otro RLock. Siguen requiriéndose un solo
proceso mutador (O4 FEAT-026) y no tomar ambos locks en orden inverso (esta clase siempre primero).
Fail-Closed: nunca reenvía una orden; toda discrepancia → EXCHANGE_DESYNC y aviso visible.
La confirmación del propietario (`confirm_startup`, `confirm_desync_release`) no pasa por aquí.
Solo PAPER (exchange simulado).
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Callable

from swingpilot.execution.exchange import OPEN_STATUSES
from swingpilot.execution.protection import EXITED, LIVE_STATES, PROTECTED
from swingpilot.risk.account import DataUnavailable

_log = logging.getLogger(__name__)
INTERVAL_WITH_POSITION = timedelta(minutes=5)
_MINUTE = timedelta(minutes=1)


class RecoveryEngine:
    def __init__(self, *, service, exchange, entry_engine, protection, exits, candles,
                 notify: Callable[[str], None]):
        """`candles.closed_candles(since_utc)` → velas de 1 min cerradas (public_sources); una
        EarlyCloseCandle es DataUnavailable (DEC-049): aviso, reintento, nunca un precio estimado."""
        if service.run_mode != "PAPER" or not callable(notify):
            raise ValueError("IMPL-5 solo concilia el exchange simulado y exige notify")
        self._svc, self._store, self._states = service, service.store, service.risk_states
        self._exchange, self._entry, self._prot, self._exits = exchange, entry_engine, protection, exits
        self._candles, self._notify = candles, notify
        self._lock = threading.RLock()
        self._last_reconcile: datetime | None = None
        self._blocking_cause: str | None = None
        self._pending_reason: str | None = None     # causa explícita si EXCHANGE_DESYNC no pudo activarse

    # ------------------------------------------------------------------ arranque (AC-035-1/4)
    def startup(self) -> dict:
        """REQ-G-038: por estado, sin reenviar nada; informe y espera de confirmación del propietario."""
        with self._lock:
            report = {"invalidated": self._svc.startup_invalidate(), "entries": {}, "protected": {},
                      "exits": {}, "stops_verified": [], "failures": []}
            for op_id in self._store.in_states(("ENTRY_PENDING",)):
                report["entries"][op_id] = self._safely(op_id, lambda o=op_id: self._entry.recover_pending(o))
            self._review_candles(report)
            for op_id in self._store.in_states(LIVE_STATES):
                state = self._store.get(op_id)["state"]
                result = self._safely(op_id, lambda o=op_id: self._protect(o))
                (report["exits"] if state == "EXIT_PENDING" else report["protected"])[op_id] = result
                if result == PROTECTED:
                    report["stops_verified"].append(op_id)
                self._note_result(report, op_id, result)
            ok = self._verify(report) and not report["failures"]
            self._finish(report, ok)
            return report

    def _protect(self, op_id: str) -> str:
        result = self._prot.ensure_protected(op_id)
        op = self._store.get(op_id)
        if result == EXITED and op is not None and op["state"] == "EXIT_PENDING":   # reintentar el cierre
            self._exits.on_exit_filled(op_id)
        return result

    @staticmethod
    def _note_result(report: dict, op_id: str, result: str) -> None:
        if result not in (PROTECTED, "EXITED", "CLOSE_SUBMITTED", "NOTHING"):
            report["failures"].append(f"{op_id}: protección {result}")

    def _review_candles(self, report: dict) -> None:
        """Q62: velas desde la última observación, entregadas al exchange; si el stop se tocó, se
        rellena como lo haría el exchange. Sin velas verificables no se asume nada (aviso)."""
        ops = self._store.in_states(LIVE_STATES)
        if not ops:
            return
        try:
            self.process_candles(ops)
        except Exception as exc:                       # DataUnavailable incluye EarlyCloseCandle (DEC-049)
            self._alert(f"velas desde la última observación no disponibles ({type(exc).__name__}): "
                        "se reintenta; sin precios estimados")
            report["failures"].append("CANDLES")

    # ------------------------------------------------------------------ ciclo periódico (AC-035-3)
    def process_candles(self, ops: list[str] | None = None) -> list:
        """Entrega al exchange las velas cerradas desde la marca durable y llama la segunda capa de
        FEAT-033 DESPUÉS de que el exchange las procesó. DataUnavailable sube a quien llama."""
        with self._lock:
            ops = ops if ops is not None else self._store.in_states(LIVE_STATES)
            mark = self._exchange.last_candle_open()
            since = mark if mark is not None else self._earliest_order(ops)
            if since is None:
                return []
            candles = self._candles.closed_candles(since)
            for c in candles:
                self._exchange.process_candle(c)
            for op_id in ops:
                result = self._safely(op_id, lambda o=op_id: self._prot.check_stop_not_executed(o, candles))
                op = self._store.get(op_id)
                if result == EXITED and op is not None and op["state"] == "EXIT_PENDING":
                    self._exits.on_exit_filled(op_id)
            return candles

    def _earliest_order(self, ops: list[str]) -> datetime | None:
        times = []
        for op_id in ops:
            for i in self._store.order_intents(op_id):
                order = self._exchange.get_order(i["client_order_id"])
                if order is not None:
                    times.append(order.placed_utc)
        return min(times).replace(second=0, microsecond=0) if times else None

    def reconcile(self, phase: str = "PERIODIC") -> bool:
        """Antes/después de cada ciclo y cada 5 min con posición. True si no hubo discrepancia.
        Una discrepancia activa EXCHANGE_DESYNC; el reintento ocurre en la siguiente llamada."""
        with self._lock:
            report = {"entries": {}, "failures": []}
            for op_id in self._store.in_states(("ENTRY_PENDING",)):
                report["entries"][op_id] = self._safely(op_id, lambda o=op_id: self._entry.recover_pending(o))
            for op_id in self._store.in_states(LIVE_STATES):
                self._note_result(report, op_id, self._safely(op_id, lambda o=op_id: self._protect(o)))
            ok = self._verify(report) and not report["failures"]
            if self._blocking_cause is not None:       # reintento de la activación pendiente (AC-037-4)
                self._activate_block(self._pending_reason or self._blocking_cause, retry=True)
                ok = False                             # esta vuelta sigue bloqueada; la siguiente ya ve EXCHANGE_DESYNC
            self._last_reconcile = self._svc._clock()
            if ok and "EXCHANGE_DESYNC" in self._states.states() and not self._unprotected():
                self._record_success(phase)
            return ok

    def tick(self) -> None:
        """Bucle del proceso (FEAT-036 lo programa): velas, reintento de cierre y, con posición, la
        reconciliación cada 5 min y el equity. Un solo hilo o este RLock."""
        with self._lock:
            ops = self._store.in_states(LIVE_STATES)
            if not ops:
                return
            try:
                self.process_candles(ops)
            except Exception as exc:                       # INV-012: la protección y el equity siguen
                self._alert(f"velas no disponibles ({type(exc).__name__}): reintento en el siguiente ciclo")
            for op_id in self._store.in_states(LIVE_STATES):
                self._safely(op_id, lambda o=op_id: self._protect(o))
            now = self._svc._clock()
            if self._last_reconcile is None or now - self._last_reconcile >= INTERVAL_WITH_POSITION:
                self.reconcile("PERIODIC")
            self._exits.update_equity()

    # ------------------------------------------------------------------ verificación
    def _verify(self, report: dict) -> bool:
        """Local contra exchange: cantidad protegida = posición; sin órdenes abiertas ajenas;
        ENTRY_PENDING sin resolver. Toda discrepancia → EXCHANGE_DESYNC."""
        problems = []
        try:
            known = set()
            for op_id in self._store.in_states(("ENTRY_PENDING",) + LIVE_STATES):
                known |= {i["client_order_id"] for i in self._store.order_intents(op_id)}
                known |= {i["client_order_id"] for i in self._store.exit_intents(op_id)}
                if self._store.get(op_id)["state"] == "ENTRY_PENDING":
                    problems.append(f"{op_id}: ENTRY_PENDING sin resolver")
            for order in self._exchange.open_orders():
                if order.client_order_id not in known and order.status in OPEN_STATUSES:
                    problems.append(f"orden abierta sin intención local: {order.client_order_id}")
            for op_id in self._store.in_states(("ENTRY_FILLED", "POSITION_OPEN")):
                if not self._has_covering_stop(op_id):
                    problems.append(f"{op_id}: sin stop propio abierto que cubra la posición")
            held = self._exchange.balances().btc_total
            local = sum(self._local_position(o) for o in self._store.in_states(LIVE_STATES))
            if held != local and not self._store.in_states(("ENTRY_PENDING",)):
                problems.append(f"BTC en el exchange {held} distinto de la posición local {local}")
        except Exception as exc:
            problems.append(f"exchange no consultable ({type(exc).__name__})")
        if self._svc.check_position_divergence():
            problems.append("divergencia de POSITION_OPEN entre máquina y almacén")
        for p in problems:
            self._states.activate_exchange_desync(p)
        if problems:
            self._alert("EXCHANGE_DESYNC: " + "; ".join(problems))
            report["failures"] += problems
        return not problems

    def _has_covering_stop(self, op_id: str) -> bool:
        """CR-005 §B: stop propio abierto con (cantidad - ejecutado) = posición restante y nivel >=
        el protegido."""
        row = self._store.protection(op_id)
        if row is None:
            return False
        remaining, level = self._local_position(op_id), Decimal(row[1])
        for i in self._store.exit_intents(op_id):
            order = self._exchange.get_order(i["client_order_id"])
            if (order is not None and order.order_type == "STOP_LOSS" and order.status in OPEN_STATUSES
                    and order.quantity - order.filled_quantity == remaining and order.level_price >= level):
                return True
        return False

    def _local_position(self, op_id: str) -> Decimal:
        row = self._store.protection(op_id)
        if row is None:
            return Decimal("0")
        sold = sum((f.quantity for i in self._store.exit_intents(op_id)
                    for f in self._exchange.fills(i["client_order_id"]) if f.side == "SELL"), Decimal("0"))
        return Decimal(row[0]) - sold

    def _finish(self, report: dict, ok: bool) -> None:
        if ok and not report["failures"] and not self._unprotected():
            self._record_success("STARTUP")
        else:       # arranque no limpio: la causa explícita retiene las entradas aunque se confirme el arranque
            reason = ("arranque pendiente: reconciliación de arranque con fallos ("
                      + ("; ".join(report["failures"]) or "no verificado") + ")")
            if not self._activate_block(reason):
                report["failures"].append("EXCHANGE_DESYNC no activado")
        payload = {"adopted_entries": {k: v for k, v in report["entries"].items() if v == "ADOPTED"},
                   "invalidated_authorizations": report["invalidated"],
                   "verified_stops": report["stops_verified"], "failures": report["failures"]}
        try:
            self._svc._emit("STARTUP_RECONCILIATION_COMPLETED", {}, payload)
        except Exception as exc:
            _log.error("STARTUP_RECONCILIATION_COMPLETED no emitido (%s)", type(exc).__name__)
        self._alert("Reconciliación de arranque terminada; modo seguro hasta tu confirmación. "
                    f"Invalidadas {len(report['invalidated'])}; stops verificados "
                    f"{len(report['stops_verified'])}; fallos {len(report['failures'])}.")

    @property
    def blocking_cause(self) -> str | None:
        """Causa de bloqueo propia mientras EXCHANGE_DESYNC no haya podido activarse (AC-037-4)."""
        return self._blocking_cause

    def _activate_block(self, reason: str, *, retry: bool = False) -> bool:
        """Activa EXCHANGE_DESYNC; si falla NO se silencia: queda `blocking_cause` (reconcile() devuelve False
        y reintenta), se registra y se avisa UNA vez por causa (los reintentos con la misma causa no repiten el aviso)."""
        try:
            self._states.activate_exchange_desync(reason)
        except Exception as exc:
            cause = f"{reason}; EXCHANGE_DESYNC no pudo activarse ({type(exc).__name__})"
            new = cause != self._blocking_cause
            self._pending_reason, self._blocking_cause = reason, cause
            where = "reintento" if retry else "arranque no limpio"
            (_log.error if new else _log.debug)("EXCHANGE_DESYNC no activado (%s; %s)", where, type(exc).__name__)
            if new:
                self._alert("BLOQUEO: " + cause)
            return False
        self._blocking_cause = self._pending_reason = None
        return True

    def _unprotected(self) -> bool:
        """Cualquier fallo al verificar cuenta como desprotegido (Fail-Closed; DEC-050)."""
        try:
            return any(not self._has_covering_stop(o)
                       for o in self._store.in_states(("ENTRY_FILLED", "POSITION_OPEN")))
        except Exception:
            return True

    def _record_success(self, phase: str) -> None:
        if "EXCHANGE_DESYNC" in self._states.states():
            self._states.record_desync_reconciliation({
                "verified": "órdenes, posición y stops coinciden con el exchange simulado",
                "timestamp_utc": self._svc._clock().astimezone(timezone.utc).isoformat(),
                "source": f"RecoveryEngine.{phase}"})

    def _safely(self, op_id: str, fn):
        try:
            return fn()
        except Exception as exc:
            self._alert(f"operación {op_id}: recuperación fallida ({type(exc).__name__}: {exc}); se reintenta")
            return "ERROR"

    def _alert(self, text: str) -> None:
        try:
            self._notify(text)
        except Exception as exc:
            _log.error("aviso fallido (%s)", type(exc).__name__)
