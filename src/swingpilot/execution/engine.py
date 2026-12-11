"""Execution Engine: entrada (FEAT-032; REQ-G-022, 032, 037, 039, 042, 075, P20; DEC-044 Q61).

`EntryEngine._send` es la ÚNICA función de `src/` que envía una orden al exchange. Antes de
enviar: puerta de ejecución, re-verificación de vigencia, bloqueos, equity y presupuesto, y
consumo del veredicto junto con la intención de orden en una sola transacción. Nunca reenvía.

IMPL-5: solo PAPER. El stop es de FEAT-033: `on_entry_filled` es obligatorio y sin valor por
defecto. Proceso mutador único: candado exclusivo sobre `<almacén>.lock`.
"""
from __future__ import annotations

import logging
from datetime import datetime
from decimal import ROUND_FLOOR, Decimal
from typing import Callable

from swingpilot.execution.lock import ProcessLock
from swingpilot.execution.exchange import (OPEN_STATUSES, DuplicateClientOrderId, Exchange, Order,
                                           OrderRejected)
from swingpilot.operations.gate import (PRICE_TOLERANCE, OrderIntent, VerdictInvalid,
                                        execution_gate, verify_verdict)
from swingpilot.paper.market import MarketPort, read_filters, read_price
from swingpilot.risk.account import DataUnavailable
from swingpilot.risk.audit import make_event
from swingpilot.risk.manager import RiskConfig, _check_account, effective_fee_rate

_log = logging.getLogger(__name__)


class EntryBlocked(RuntimeError):
    """No se envió ninguna orden."""


def _floor(quantity: Decimal, step: Decimal) -> Decimal:
    return (quantity / step).to_integral_value(rounding=ROUND_FLOOR) * step


def _iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def read_entry_zone(proposal: dict) -> tuple[Decimal, Decimal]:
    """Sin zona de entrada verificable no hay orden (DEC-046)."""
    try:
        zone = proposal["entry_zone"]
        low, high = Decimal(str(zone["min"])), Decimal(str(zone["max"]))
        valid = low.is_finite() and high.is_finite() and 0 < low <= high
    except Exception as exc:
        raise EntryBlocked("zona de entrada ausente o no verificable") from exc
    if not valid:
        raise EntryBlocked("zona de entrada no verificable")
    return low, high


def price_rejection(estimated: Decimal, zone: tuple[Decimal, Decimal], tolerance: Decimal,
                    authorized: Decimal) -> str | None:
    """Doble validación del precio estimado de ejecución (DEC-046 punto 1)."""
    low, high = zone[0] * (1 - tolerance), zone[1] * (1 + tolerance)
    if not low <= estimated <= high:
        return f"precio estimado {estimated} fuera de la zona de entrada ampliada [{low}, {high}]"
    if abs(estimated - authorized) / authorized > PRICE_TOLERANCE:
        return f"precio estimado {estimated} a más de 0.5 % del autorizado {authorized}"
    return None


class EntryEngine:
    def __init__(self, *, service, exchange: Exchange, market: MarketPort, account_provider,
                 on_entry_filled: Callable[[str, Decimal], None], notify: Callable[[str], None],
                 zone_tolerance: Decimal = PRICE_TOLERANCE,
                 on_equity_changed: Callable[[], object] | None = None,
                 process_lock: ProcessLock | None = None):
        """`on_entry_filled(operation_id, cantidad_ejecutada)`: protección de la posición.
        `notify(texto)`: aviso al propietario. `zone_tolerance`: 0..0.5 % (DEC-046)."""
        if service.run_mode != "PAPER":
            raise ValueError(f"IMPL-5 solo ejecuta órdenes simuladas, no {service.run_mode}")
        if not callable(on_entry_filled):
            raise ValueError("on_entry_filled obligatorio: sin protección no se envían entradas")
        self._svc, self._store, self._states = service, service.store, service.risk_states
        self._exchange, self._market, self._account = exchange, market, account_provider
        if not callable(notify):
            raise ValueError("notify obligatorio")
        if not (isinstance(zone_tolerance, Decimal) and zone_tolerance.is_finite()
                and 0 <= zone_tolerance <= PRICE_TOLERANCE):
            raise ValueError(f"tolerancia de zona no admitida: {zone_tolerance!r}")
        self._on_equity = on_equity_changed       # FEAT-034: equity tras cada entrada; opcional
        self._on_filled, self._notify, self._zone_tolerance = on_entry_filled, notify, zone_tolerance
        # FEAT-036: el proceso aporta UN candado para todos sus escritores; sin él, uno propio.
        self._owns_lock = process_lock is None
        self._lock = process_lock if process_lock is not None else ProcessLock(f"{self._store.path}.lock")
        self._closed_flag = self._lock.closed
        self._states.wire_cancel_pending_entries(self.cancel_pending_entries)

    def close(self) -> None:
        if self._closed_flag:
            return
        self._closed_flag = True
        self._states.wire_cancel_pending_entries(self._closed)
        if self._owns_lock:
            self._lock.close()

    @staticmethod
    def _closed() -> None:
        raise RuntimeError("motor de ejecución cerrado: entradas pendientes no canceladas")

    # ------------------------------------------------------------------ entrada
    def execute_entry(self, operation_id: str) -> dict:
        """AUTHORIZED → ENTRY_PENDING → ENTRY_FILLED | ENTRY_FAILED. Devuelve la operación.
        `EntryBlocked` / `GateRejected`: no se envió nada."""
        if self._closed_flag or self._lock.closed:
            raise EntryBlocked("motor de ejecución cerrado")
        op = self._store.get(operation_id)
        if op is None or op["state"] != "AUTHORIZED":
            raise EntryBlocked(f"operación no autorizada: {op and op['state']}")
        try:
            zone = read_entry_zone(op["record"]["proposal"])
        except EntryBlocked as exc:       # defecto permanente de la propuesta (DEC-046)
            self._svc._gate_invalidate(operation_id, str(exc), integrity=False)
            raise
        try:
            price = read_price(self._market, self._svc._clock).value
            filters = read_filters(self._market, self._svc._clock)
            step = filters.step_size
            ha = op["record"]["human_authorization"]
            entry = Decimal(ha["price_limits"]["entry_max"])
            stop = Decimal(ha["price_limits"]["stop_loss_min"])
            maximum = _floor(Decimal(ha["max_quantity"]), step)
            estimated = price * (1 + RiskConfig().slippage_rate)
            quantity = maximum
            # DEC-046 punto 4: el sizing ya reserva el slippage; solo reduce el precio de mercado
            if price > entry > stop:
                bound = maximum * (entry - stop)
                quantity = (bound / (price - stop) / step).to_integral_value(rounding=ROUND_FLOOR) * step
                if quantity * (price - stop) > bound:
                    quantity -= step
        except Exception as exc:          # transitorio: sigue AUTHORIZED; la vigencia aplica
            raise EntryBlocked(f"dato no verificable al enviar: {exc}") from exc
        intent = OrderIntent(operation_id, "BTC/USDT", "LONG", quantity, price)
        verdict = execution_gate(intent, service=self._svc, step_size=step)
        reason = price_rejection(estimated, zone, self._zone_tolerance, entry)
        if reason is None and (quantity < filters.min_qty or quantity * price < filters.min_notional):
            reason = f"cantidad {quantity} no cumple minQty/minNotional"
        if reason is not None:
            self._svc._gate_invalidate(operation_id, reason, integrity=False)
            raise EntryBlocked(reason)
        if quantity < maximum:             # sin auditoría no hay envío
            self._audit(operation_id, "POSITION_SIZING", "EXECUTION_REDUCTION", "APPROVED",
                        "cantidad reducida al enviar (DEC-046)",
                        {"authorized_quantity": str(maximum), "authorized_entry": str(entry),
                         "stop": str(stop), "market_price": str(price)}, {"quantity": str(quantity)})
        self._recheck(operation_id, verdict)
        now = self._svc._clock()
        now_utc = _iso(now)
        try:
            verify_verdict(verdict, store=self._store, to_state="ENTRY_PENDING", now_utc=now_utc)
        except VerdictInvalid as exc:
            if now_utc <= op["record"]["human_authorization"]["valid_until_utc"]:
                raise
            self._svc._gate_invalidate(operation_id, "autorización vencida", integrity=False)
            raise EntryBlocked("autorización vencida") from exc
        # si la auditoría del consumo falla, la excepción impide el envío
        try:
            self._svc._emit("OPERATION_STATE_CHANGED", op["record"], {
                "operation_id": operation_id, "previous_state": "AUTHORIZED", "new_state": "ENTRY_PENDING",
                "reason": f"veredicto {verdict.verdict_id} consumido"})
        except Exception as exc:
            self._states.on_failure_with_preserved_state(
                operation_id, "ENTRY_PENDING", f"auditoría del consumo fallida: {type(exc).__name__}")
            raise
        self._send(operation_id)
        return self._store.get(operation_id)

    def _recheck(self, operation_id: str, verdict) -> None:
        """Al consumir: vigencia, bloqueos (DEC-042), equity y presupuesto (verificaciones 1-3)."""
        rec = self._store.get(operation_id)["record"]
        now = self._svc._clock()
        valid_until = datetime.fromisoformat(
            rec["human_authorization"]["valid_until_utc"].replace("Z", "+00:00"))
        locks = self._states.active_locks()
        if now > valid_until:
            reason = "autorización vencida"
        elif locks or "POSITION_OPEN" in self._states.states():
            reason = f"bloqueos activos: {locks or ['POSITION_OPEN']}"
        else:
            cfg = RiskConfig()
            try:
                a = _check_account(self._account, self._svc._clock, self._svc.run_mode, cfg)
            except Exception as exc:      # transitorio: sin cambio de estado
                raise EntryBlocked(f"cuenta no verificable: {exc}") from exc
            q, p, stop = verdict.quantity, verdict.price, verdict.stop_loss_min
            fee, slip = effective_fee_rate(a.fee_rate, cfg), cfg.slippage_rate
            budget = (a.cash_usdt + a.btc_total * a.price_btc_usdt) * cfg.risk_fraction
            risk = q * ((p - stop) + (fee + slip) * (p + stop)) + cfg.fixed_costs_usdt
            if risk > budget:
                reason = f"riesgo {risk} excede el presupuesto {budget} (INV-001)"
            elif q * p * (1 + fee + slip) > a.cash_usdt:
                reason = "efectivo insuficiente"
            else:
                return
        self._svc._gate_invalidate(operation_id, reason, integrity=False)
        raise EntryBlocked(reason)

    def _send(self, operation_id: str) -> None:
        """ÚNICO envío de órdenes. Exige ENTRY_PENDING y la intención persistida."""
        if self._store.get(operation_id)["state"] != "ENTRY_PENDING":
            raise EntryBlocked("sin veredicto consumido")
        intent = self._store.order_intents(operation_id)[-1]
        cid, quantity = intent["client_order_id"], Decimal(intent["quantity"])
        try:
            order = self._exchange.submit_market(cid, "BUY", quantity)
        except DuplicateClientOrderId as exc:     # orden ajena con ese id: nunca se adopta
            self._unknown(operation_id, exc)
            return
        except (OrderRejected, DataUnavailable) as exc:
            self._event("ORDER_REJECTED", operation_id, client_order_id=cid, reason=str(exc))
            self._svc.transition(operation_id, "ENTRY_FAILED", f"orden no colocada: {type(exc).__name__}")
            return
        except Exception as exc:
            self._reconcile(operation_id, intent, exc)
            return
        self._event("ORDER_SUBMITTED", operation_id, client_order_id=cid, quantity=str(quantity))
        self._settle(operation_id, order)

    @staticmethod
    def _is_ours(intent: dict, order: Order) -> bool:
        return (order.side == "BUY" and order.order_type == "MARKET"
                and order.quantity == Decimal(intent["quantity"]))

    def _reconcile(self, operation_id: str, intent: dict, error: Exception) -> None:
        """Una sola consulta tras un envío de resultado incierto; nunca reenvía."""
        cid = intent["client_order_id"]
        try:
            order = self._exchange.get_order(cid)
        except Exception as exc:
            _log.error("operación %s: orden no consultable (%s)", operation_id, type(exc).__name__)
            order = None
        if order is None or not self._is_ours(intent, order):
            self._unknown(operation_id, error)
            return
        self._event("ORDER_SUBMITTED", operation_id, client_order_id=cid, quantity=str(order.quantity))
        self._settle(operation_id, order)

    # ------------------------------------------------------------------ resultado
    def _settle(self, operation_id: str, order: Order) -> None:
        """Registra cada ejecución, cancela el remanente abierto y adopta lo ejecutado."""
        cid = order.client_order_id
        try:
            done = Decimal("0")
            for f in self._exchange.fills(cid):
                done += f.quantity
                if self._store.fill_reported(f.fill_id):
                    continue                       # ya registrada antes de la caída: sin duplicado
                self._event("ORDER_FILLED" if done == order.quantity else "ORDER_PARTIALLY_FILLED",
                            operation_id, client_order_id=cid, fill_id=f.fill_id, quantity=str(f.quantity),
                            price=str(f.price), fee_usdt=str(f.fee_usdt))
                self._store.mark_fill_reported(f.fill_id)
        except Exception as exc:
            _log.error("operación %s: ejecuciones no consultables (%s)", operation_id, type(exc).__name__)
        if order.status in OPEN_STATUSES:
            try:
                order = self._exchange.cancel(cid)
                if order.status in OPEN_STATUSES:
                    raise RuntimeError("la orden sigue abierta")
            except Exception as exc:
                # Si cancel() lanza, `order` es la foto previa a la cancelación: la cantidad
                # protegida puede quedar corta y la recuperación (FEAT-035) debe conciliarla.
                try:
                    self._unknown(operation_id, exc)
                finally:
                    if order.filled_quantity > 0:  # REQ-G-031: proteger también los parciales
                        self._protect(operation_id, order.filled_quantity)
                if order.filled_quantity > 0:
                    self._verify_fills(operation_id, cid)
                return
            self._event("ORDER_CANCELLED", operation_id, client_order_id=cid,
                        filled_quantity=str(order.filled_quantity))
        executed = order.filled_quantity
        if executed <= 0:
            self._svc.transition(operation_id, "ENTRY_FAILED", "sin ejecución")
            return
        try:
            self._svc.transition(operation_id, "ENTRY_FILLED", f"ejecutado {executed}")
            stop = self._store.get(operation_id)["record"]["human_authorization"]["price_limits"]["stop_loss_min"]
            self._states.on_position_opened(operation_id, Decimal(stop))
        except Exception as exc:
            self._manual_review(operation_id, f"apertura de posición no registrada: {type(exc).__name__}")
            raise
        finally:
            self._protect(operation_id, executed)
        self._verify_fills(operation_id, cid)
        if self._on_equity is not None:
            try:
                self._on_equity()
            except Exception as exc:       # el equity no puede interrumpir la protección
                self._warn(operation_id, f"equity no actualizado: {type(exc).__name__}")

    def _verify_fills(self, operation_id: str, cid: str) -> None:
        """DEC-046 punto 3: precio medio y costos reales contra lo autorizado. Solo audita y
        avisa: no vende ni bloquea."""
        try:
            ha = self._store.get(operation_id)["record"]["human_authorization"]
            entry = Decimal(ha["price_limits"]["entry_max"])
            stop = Decimal(ha["price_limits"]["stop_loss_min"])
            cfg = RiskConfig()
            fee, slip = effective_fee_rate(None, cfg), cfg.slippage_rate
            fills = self._exchange.fills(cid)
            quantity = sum(f.quantity for f in fills)
            notional = sum(f.quantity * f.price for f in fills)
            fees = sum(f.fee_usdt for f in fills)
            average = notional / quantity
            loss = notional - quantity * stop + fees + quantity * stop * (fee + slip)
            step = read_filters(self._market, self._svc._clock).step_size
            maximum = _floor(Decimal(ha["max_quantity"]), step)
            # `fee*slip*entry`: la comisión se cobra sobre el nocional ya deslizado
            allowed = maximum * ((entry - stop) + (fee + slip) * (entry + stop) + fee * slip * entry)
            breaches = []
            if abs(average - entry) / entry > PRICE_TOLERANCE:
                breaches.append(f"precio medio {average} a más de 0.5 % de {entry}")
            if fees > notional * fee:
                breaches.append(f"comisiones {fees} sobre la tasa prevista {fee}")
            if loss > allowed:
                breaches.append(f"pérdida hasta el stop {loss} sobre la autorizada {allowed}")
            if not breaches:
                return
            reason = "; ".join(breaches)
        except Exception as exc:
            self._warn(operation_id, f"ejecución no verificable: {type(exc).__name__}")
            return
        try:
            self._audit(operation_id, "TRADE_VALIDATION", "POST_FILL", "BLOCKED", reason,
                        {"client_order_id": cid, "authorized_entry": str(entry)},
                        {"average_price": str(average), "fees_usdt": str(fees), "loss_to_stop": str(loss)})
        except Exception as exc:       # integridad (DEC-046)
            self._warn(operation_id, reason)
            self._manual_review(operation_id, f"auditoría POST_FILL fallida: {type(exc).__name__}")
            return
        self._warn(operation_id, reason)

    def _warn(self, operation_id: str, reason: str) -> None:
        try:
            self._notify(f"Operación {operation_id}: desviación tras la ejecución: {reason}")
        except Exception as exc:
            _log.error("operación %s: aviso fallido (%s)", operation_id, type(exc).__name__)

    def _manual_review(self, operation_id: str, error: str) -> None:
        self._states.on_failure_with_preserved_state(
            operation_id, self._store.get(operation_id)["state"], error)

    def _audit(self, operation_id, event_type, stage, decision, reason, inputs, result) -> None:
        states = self._states.states()
        self._svc._audit.append(make_event(
            event_type=event_type, correlation_id=self._store.get(operation_id)["record"]["proposal"]["correlation_id"],
            # la reducción al enviar sigue a la autorización; la verificación POST_FILL, a la ejecución
            causation_id=(self._svc.entry_fill_message_id(operation_id) if stage == "POST_FILL"
                          else self._svc.authorization_event_id(operation_id)),
            timestamp_utc=_iso(self._svc._clock()),
            inputs=dict(inputs, stage=stage), formula="DEC-046: precio y cantidad de la entrada",
            result=dict(result, stage=stage), state_before=states, state_after=states, account_source=None,
            operation_id=operation_id, decision=decision, reason=reason))

    def _protect(self, operation_id: str, executed: Decimal) -> None:
        try:
            self._on_filled(operation_id, executed)
        except Exception as exc:
            reason = f"protección de la entrada fallida: {type(exc).__name__}"
            self._warn(operation_id, reason)
            self._manual_review(operation_id, reason)

    def _unknown(self, operation_id: str, exc: Exception) -> None:
        """Resultado desconocido: conserva ENTRY_PENDING, EXCHANGE_DESYNC, sin reenvío."""
        self._states.activate_exchange_desync(f"entrada {operation_id}: {type(exc).__name__}")

    def _event(self, mtype: str, operation_id: str, **payload) -> None:
        """Auditoría posterior al envío: su fallo no puede impedir la protección."""
        try:
            self._svc._emit(mtype, self._store.get(operation_id)["record"],
                            dict(payload, operation_id=operation_id))
        except Exception as exc:
            try:
                self._manual_review(operation_id, f"auditoría de {mtype} fallida: {type(exc).__name__}")
            except Exception as failure:
                _log.critical("operación %s: auditoría de %s y MANUAL_REVIEW fallidas (%s)",
                              operation_id, mtype, type(failure).__name__)

    # ------------------------------------------------------------------ REQ-G-022 (2)
    def recover_pending(self, operation_id: str) -> str:
        """FEAT-035 (REQ-G-038): ENTRY_PENDING tras caída o con el exchange mudo. Consulta por id de
        cliente y NUNCA envía: ejecutada (total o parcial) se adopta, remanente abierto se cancela,
        sin ejecución → ENTRY_FAILED, inexistente → INVALIDATED, sin respuesta → se conserva con
        EXCHANGE_DESYNC. Devuelve ADOPTED | NONE | UNVERIFIED | FOREIGN | SKIPPED."""
        op = self._store.get(operation_id)
        if op is None or op["state"] != "ENTRY_PENDING":
            return "SKIPPED"
        intents = self._store.order_intents(operation_id)
        if not intents:
            self._svc.transition(operation_id, "INVALIDATED", "reinicio: sin intención de orden (REQ-G-038)")
            return "NONE"
        intent = intents[-1]
        try:
            order = self._exchange.get_order(intent["client_order_id"])
        except Exception as exc:                   # sin respuesta: se conserva ENTRY_PENDING
            self._unknown(operation_id, exc)
            return "UNVERIFIED"
        if order is None:
            self._svc.transition(operation_id, "INVALIDATED", "reinicio: orden inexistente, sin reenvío (REQ-G-038)")
            return "NONE"
        if not self._is_ours(intent, order):
            self._unknown(operation_id, LookupError("orden ajena con el identificador de cliente"))
            return "FOREIGN"
        if not self._svc.event_exists(operation_id, "ORDER_SUBMITTED", order.client_order_id):
            self._event("ORDER_SUBMITTED", operation_id, client_order_id=order.client_order_id,
                        quantity=str(order.quantity), recovered=True)
        self._settle(operation_id, order)
        return "ADOPTED"

    def cancel_pending_entries(self) -> None:
        """AUTHORIZED → INVALIDATED; ENTRY_PENDING con orden en el exchange → cancelar y adoptar."""
        for operation_id in self._store.in_states(("AUTHORIZED", "ENTRY_PENDING")):
            try:
                op = self._store.get(operation_id)
                if op["state"] == "AUTHORIZED":
                    self._svc._gate_invalidate(operation_id, "entrada pendiente cancelada (REQ-G-022)",
                                               integrity=False)
                    continue
                intent = self._store.order_intents(operation_id)[-1]
                order = self._exchange.get_order(intent["client_order_id"])
                # inexistente o ajena: no se cancela ni se adopta; la decide FEAT-035
                if order is None or not self._is_ours(intent, order):
                    self._unknown(operation_id, LookupError("orden inexistente o ajena"))
                else:
                    self._settle(operation_id, order)
            except Exception as exc:
                self._unknown(operation_id, exc)
