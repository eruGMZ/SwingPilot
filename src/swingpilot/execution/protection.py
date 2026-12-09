"""Stops y cierre protector (FEAT-033; REQ-G-024, 027, 031, 037; data_flow.md §2; B.6).

`ProtectionEngine._send` es la única función de este módulo que escribe en el exchange, y solo
con la intención ya persistida en state.db. Ninguna acción de protección consulta bloqueos ni
modo seguro. Los métodos públicos no propagan fallos de colocación: avisan y activan Fail-Closed.

IMPL-5: solo exchange simulado. El resultado de la salida (PnL, ledger, CLOSED) es de FEAT-034:
`on_exit_filled(operation_id)` es obligatorio, se llama con la operación en EXIT_PENDING y debe
ser idempotente. `ensure_protected` es la entrada idempotente para FEAT-035.
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Callable, Sequence

from swingpilot.execution.exchange import (OPEN_STATUSES, DuplicateClientOrderId, Exchange, Order,
                                           OrderRejected)
from swingpilot.operations.store import POSITION_STATES
from swingpilot.paper.market import Candle, MarketPort, read_price
from swingpilot.risk.account import DataUnavailable
from swingpilot.risk.audit import make_event
from swingpilot.risk.manager import RiskConfig

_log = logging.getLogger(__name__)

LIVE_STATES = ("ENTRY_PENDING",) + POSITION_STATES

PROTECTED = "PROTECTED"
UNPROTECTED = "UNPROTECTED"
CLOSE_SUBMITTED = "CLOSE_SUBMITTED"
EXITED = "EXITED"
NOTHING = "NOTHING"
IN_PROGRESS = "IN_PROGRESS"
MANUAL_EXIT_PREFIX = "salida manual"      # motivo de la venta voluntaria pedida por el propietario

_MINUTE = timedelta(minutes=1)


class _Unverifiable(RuntimeError):
    """El estado de una orden no se puede conocer: no se actúa sobre suposiciones."""


def _matches(intent: dict, order: Order) -> bool:
    level = None if intent["level_price"] is None else Decimal(intent["level_price"])
    return (order.side == intent["side"] and order.order_type == intent["order_type"]
            and order.quantity == Decimal(intent["quantity"]) and order.level_price == level)


class ProtectionEngine:
    def __init__(self, *, service, exchange: Exchange, market: MarketPort,
                 notify: Callable[[str], None], on_exit_filled: Callable[[str], None]):
        if service.run_mode != "PAPER":
            raise ValueError(f"IMPL-5 solo ejecuta órdenes simuladas, no {service.run_mode}")
        if not callable(notify):
            raise ValueError("notify obligatorio")
        if not callable(on_exit_filled):
            raise ValueError("on_exit_filled obligatorio (FEAT-034)")
        self._svc, self._store, self._states = service, service.store, service.risk_states
        self._exchange, self._market = exchange, market
        self._notify, self._on_exit = notify, on_exit_filled
        self._mutex = threading.RLock()       # serializa toda acción de protección entre hilos
        self._rejected: set[str] = set()      # ids rechazados de forma definitiva (en este proceso)
        self._active: set[str] = set()
        self._dirty: set[str] = set()

    # ------------------------------------------------------------------ entradas públicas
    def on_entry_filled(self, operation_id: str, executed_qty: Decimal) -> None:
        """Idempotente: guarda la mayor cantidad conocida (la protección nunca se encoge)."""
        if not isinstance(executed_qty, Decimal) or not executed_qty.is_finite() or executed_qty <= 0:
            raise ValueError(f"cantidad ejecutada no válida: {executed_qty!r}")
        row = self._store.protection(operation_id)
        stop = row[1] if row else self._authorized_stop(operation_id)
        if row and executed_qty < Decimal(row[0]):
            self._states.activate_exchange_desync(f"{operation_id}: cantidad ejecutada menor que la registrada")
            self._warn(operation_id, f"cantidad ejecutada {executed_qty} menor que {row[0]}: se conserva la mayor")
            executed_qty = Decimal(row[0])
        self._store.set_protection(operation_id, str(executed_qty), str(stop))
        self.ensure_protected(operation_id)

    def ensure_protected(self, operation_id: str) -> str:
        """Idempotente. Reentrante: la llamada interior solo pide otra pasada a la exterior."""
        return self._guarded(operation_id, self._run)

    def check_stop_not_executed(self, operation_id: str, candles: Sequence[Candle]) -> str:
        """Segunda capa (data_flow.md §2; DEC-047 punto 3). El monitor la llama DESPUÉS de que el
        exchange procesó `candles` (velas de 1 min); sin disparo equivale a `ensure_protected`."""
        return self._guarded(operation_id, lambda oid: self._second_layer(oid, candles))

    def _guarded(self, operation_id: str, first: Callable[[str], str]) -> str:
        with self._mutex:
            return self._guarded_locked(operation_id, first)

    def _guarded_locked(self, operation_id: str, first: Callable[[str], str]) -> str:
        if operation_id in self._active:
            self._dirty.add(operation_id)
            return IN_PROGRESS
        self._active.add(operation_id)
        try:
            step, exited = first, False
            for _ in range(3):
                self._dirty.discard(operation_id)
                result = step(operation_id)
                exited = exited or result == EXITED
                step = self._run
                if operation_id not in self._dirty:
                    break
            else:
                self._warn(operation_id, "protección sin estabilizar tras 3 pasadas: revisar")
            return EXITED if exited and result == NOTHING else result
        except _Unverifiable as exc:
            self._states.activate_exchange_desync(f"protección {operation_id}: {exc}")
            self._warn(operation_id, f"protección no verificable: {exc}")
            return UNPROTECTED
        except Exception as exc:
            self._review(operation_id, f"protección fallida: {type(exc).__name__}")
            return UNPROTECTED
        finally:
            self._active.discard(operation_id)
            self._dirty.discard(operation_id)

    def sell_position(self, operation_id: str, reason: str) -> str:
        """Salida voluntaria (FEAT-034): señal de estrategia, take-profit o instrucción manual.
        Solo desde POSITION_OPEN: EXIT_PENDING persistido antes de enviar, se cancela el stop y
        se vende `entrada - vendido` (nunca más que la posición, nunca dos veces la misma salida)."""
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("motivo de salida obligatorio")
        return self._guarded(operation_id, lambda oid: self._sell(oid, reason))

    def _sell(self, operation_id: str, reason: str) -> str:
        op, row = self._store.get(operation_id), self._store.protection(operation_id)
        if op is None or op["state"] != "POSITION_OPEN" or row is None:
            return NOTHING
        return self._close(operation_id, Decimal(row[0]), voluntary=reason)

    def adjust_stop(self, operation_id: str, requested_stop: Decimal) -> bool:
        """STOP_ADJUSTMENT_REQUESTED (B.6): solo sube. True si el stop nuevo quedó activo."""
        with self._mutex:                 # DEC-050: serializado con toda acción de protección
            return self._adjust_stop_locked(operation_id, requested_stop)

    def _adjust_stop_locked(self, operation_id: str, requested_stop: Decimal) -> bool:
        op = self._store.get(operation_id)
        row = self._store.protection(operation_id)
        if operation_id in self._active:
            return False
        if op is None or op["state"] not in ("ENTRY_FILLED", "POSITION_OPEN") or row is None:
            return False
        current = Decimal(row[1])
        valid = isinstance(requested_stop, Decimal) and requested_stop.is_finite()
        if not valid or requested_stop <= current:
            self._audit_rejected_stop(op, current, requested_stop)
            return False
        price = self._price()
        if price is None or requested_stop >= price:      # no se retira un stop que sirve
            self._audit_rejected_stop(op, current, requested_stop, f"no aplicable con precio {price}")
            self._warn(operation_id, f"stop {requested_stop} no aplicable con precio {price}; sigue {current}")
            return False
        if not self._states.validate_stop_adjustment(operation_id, requested_stop, apply=False):
            return False
        self._store.set_protection(operation_id, row[0], str(requested_stop))
        result = self.ensure_protected(operation_id)
        entry_qty, level = self._store.protection(operation_id)
        applied = result == PROTECTED and Decimal(level) == requested_stop
        if not applied and Decimal(level) == requested_stop:
            self._store.set_protection(operation_id, entry_qty, str(current))
        self._states.confirm_stop(operation_id, requested_stop, applied=applied)
        return applied

    # ------------------------------------------------------------------ evaluación
    def _run(self, operation_id: str) -> str:
        op = self._store.get(operation_id)
        if op is None or op["state"] not in LIVE_STATES:
            return NOTHING
        row = self._store.protection(operation_id) or self._recover_entry(operation_id)
        if row is None:
            return NOTHING
        entry_qty, level = Decimal(row[0]), Decimal(row[1])
        remaining, open_orders = self._position(operation_id, entry_qty)
        if remaining <= 0:
            return self._exited(operation_id, open_orders, remaining)
        if any(o.order_type == "MARKET" for _, o in open_orders):      # nunca vender dos veces
            self._review(operation_id, "venta a mercado aún abierta: no se envía otra")
            return CLOSE_SUBMITTED
        stops = [o for _, o in open_orders if o.order_type == "STOP_LOSS"]
        active = [o.level_price for o in stops
                  if o.quantity - o.filled_quantity == remaining and o.level_price >= level]
        if active:
            # Adoptar un stop propio abierto MÁS ALTO que el registrado es deliberado: una
            # colocación incierta que sí quedó nunca se baja.
            if max(active) > level:
                self._store.set_protection(operation_id, str(entry_qty), str(max(active)))
                self._states.confirm_stop(operation_id, max(active))
            adopted = next(i for i, o in open_orders if o.order_type == "STOP_LOSS"
                           and o.quantity - o.filled_quantity == remaining and o.level_price == max(active))
            # Defensiva; inalcanzable en el orden actual de operaciones (_close cancela el stop antes
            # de añadir la intención MARKET). Se conserva: si el orden cambiara, la venta ya enviada
            # se completa con el MISMO id (DEC-050).
            if op["state"] == "EXIT_PENDING" and self._sale_unresolved(operation_id):
                return self._close(operation_id, entry_qty)    # venta ya enviada o incierta: se completa con el MISMO id
            self._cancel_extras(operation_id, adopted, open_orders, entry_qty, remaining)
            self._recovered_stop_event(operation_id, adopted, remaining)
            self._protected(operation_id, "stop activo verificado")
            return PROTECTED
        price = self._price()
        if price is None:
            self._states.activate_data_unavailable(f"protección {operation_id}: precio no disponible")
            self._warn(operation_id, "posición sin stop verificado y sin precio: no se vende a ciegas")
        elif price <= level and not stops:
            return self._close(operation_id, entry_qty)
        previous = stops[0] if stops else None
        if open_orders:
            if not self._cancel_all(operation_id, open_orders):
                return UNPROTECTED
            remaining, open_orders = self._position(operation_id, entry_qty)
            if remaining <= 0:
                return self._exited(operation_id, open_orders, remaining)
        if price is not None and price <= level and (previous is None or price <= previous.level_price):
            return self._close(operation_id, entry_qty)
        if self._place(operation_id, remaining, level, price, replaced=previous is not None):
            return self._protected(operation_id)
        if previous is not None:          # restaurar la protección que se retiró
            old_qty = min(previous.quantity - previous.filled_quantity, remaining)
            old_level = previous.level_price
            self._store.set_protection(operation_id, str(entry_qty), str(old_level))
            if self._place(operation_id, old_qty, old_level, self._price(), replaced=True):
                self._warn(operation_id, f"reemplazo fallido: stop restaurado en {old_level} por {old_qty}")
                return PROTECTED if old_qty == remaining else UNPROTECTED
            level = old_level
        price = self._price()
        if price is not None and price <= level:
            return self._close(operation_id, entry_qty)
        self._warn(operation_id, f"POSICIÓN SIN STOP: {remaining} BTC, stop previsto {level}")
        return UNPROTECTED

    def _second_layer(self, operation_id: str, candles: Sequence[Candle]) -> str:
        result = self._run(operation_id)
        if result != PROTECTED:
            return result
        entry_qty, level = (Decimal(v) for v in self._store.protection(operation_id))
        remaining, open_orders = self._position(operation_id, entry_qty)
        stop = next((o for _, o in open_orders if o.order_type == "STOP_LOSS"
                     and o.quantity - o.filled_quantity == remaining and o.level_price == level), None)
        if stop is None:
            return result
        now = self._svc._clock()
        closed = [c for c in candles if c.open_utc + _MINUTE <= now]
        if not any(c.open_utc >= stop.placed_utc and c.low <= level
                   and any(d.open_utc >= c.open_utc + _MINUTE for d in closed) for c in closed):
            return result
        if self._store.get(operation_id)["state"] == "ENTRY_PENDING":
            # sin compra terminada no habrá venta: el stop que trabaja se deja puesto
            entry_qty = self._settle_entry(operation_id, entry_qty)
            if entry_qty is None:
                return result
        self._warn(operation_id, f"stop {level} alcanzado sin ejecución: cancelar y vender a mercado")
        if not self._cancel_all(operation_id, open_orders):
            return UNPROTECTED
        current = self._get(stop.client_order_id)
        if current is None or current.status in OPEN_STATUSES:
            raise _Unverifiable("cancelación del stop no confirmada")
        return self._close(operation_id, entry_qty)

    def _cancel_extras(self, operation_id: str, adopted: dict, open_orders: list,
                       entry_qty: Decimal, remaining: Decimal) -> None:
        """Queda un solo stop: se cancela toda orden propia salvo el adoptado y su pareja OCO
        (dos stops que disparan venderían dos veces)."""
        keep = (adopted["client_order_id"], adopted["pair_id"])
        extras = [(i, o) for i, o in open_orders if o.client_order_id not in keep]
        if not extras:
            return
        ok = self._cancel_all(operation_id, extras)
        for _, order in extras:
            current = self._get(order.client_order_id)
            ok = ok and (current is None or current.status not in OPEN_STATUSES)
        if not ok:
            self._states.activate_exchange_desync(f"{operation_id}: orden de salida sobrante sin cancelar")
            self._review(operation_id, "hay más de un stop abierto y no se pudo cancelar el sobrante")
        if self._position(operation_id, entry_qty)[0] != remaining:   # el sobrante llegó a ejecutar
            self._dirty.add(operation_id)

    def _protected(self, operation_id: str, reason: str = "stop activo") -> str:
        state = self._store.get(operation_id)["state"]
        if state in ("ENTRY_FILLED", "EXIT_PENDING"):
            exit_reason = self._store.last_transition_reason(operation_id, "EXIT_PENDING") or ""
            if self._to(operation_id, "POSITION_OPEN", reason) and state == "EXIT_PENDING" \
                    and exit_reason.startswith(MANUAL_EXIT_PREFIX):
                self._warn(operation_id, f"la salida manual no se ejecutó ({exit_reason}); el stop sigue activo: "
                                         "repite la instrucción si aún la quieres")
        return PROTECTED

    def _sale_unresolved(self, operation_id: str) -> bool:
        """Última intención = venta a mercado que no consta en el exchange (enviada o incierta)."""
        intents = self._store.exit_intents(operation_id)
        return bool(intents) and intents[-1]["order_type"] == "MARKET" and self._get(intents[-1]["client_order_id"]) is None

    def _recovered_stop_event(self, operation_id: str, intent: dict, quantity: Decimal) -> None:
        """Tras una caída el stop pudo quedar aceptado sin su evento: se registra una sola vez."""
        cid = intent["client_order_id"]
        if any(self._svc.event_exists(operation_id, m, cid) for m in ("STOP_ORDER_PLACED", "STOP_ORDER_REPLACED")):
            return
        self._event("STOP_ORDER_PLACED", operation_id, client_order_id=cid, order_type=intent["order_type"],
                    quantity=str(quantity), stop_price=str(intent["level_price"]), recovered=True)

    def _authorized_stop(self, operation_id: str) -> Decimal:
        record = self._store.get(operation_id)["record"]
        return Decimal(record["human_authorization"]["price_limits"]["stop_loss_min"])

    def _recover_entry(self, operation_id: str) -> tuple[str, str] | None:
        """Sin aviso previo de la entrada (caída): adopta lo ejecutado solo si la orden coincide."""
        intents = self._store.order_intents(operation_id)
        if not intents:
            return None
        order = self._get(intents[-1]["client_order_id"])
        if order is None or order.filled_quantity <= 0:
            return None
        if (order.side, order.order_type, order.quantity) != ("BUY", "MARKET", Decimal(intents[-1]["quantity"])):
            raise _Unverifiable("la orden de entrada no coincide con su intención")
        row = (str(order.filled_quantity), str(self._authorized_stop(operation_id)))
        self._store.set_protection(operation_id, *row)
        return row

    def _get(self, cid: str) -> Order | None:
        try:
            return self._exchange.get_order(cid)
        except Exception as exc:
            raise _Unverifiable(f"orden no consultable ({type(exc).__name__})") from exc

    def _fills(self, cid: str) -> list:
        try:
            return self._exchange.fills(cid)
        except Exception as exc:
            raise _Unverifiable(f"ejecuciones no consultables ({type(exc).__name__})") from exc

    def _position(self, operation_id: str, entry_qty: Decimal) -> tuple[Decimal, list]:
        """(cantidad aún en posición, órdenes propias abiertas). Registra las ventas nuevas."""
        sold, open_orders = Decimal("0"), []
        for intent in self._store.exit_intents(operation_id):
            order = self._get(intent["client_order_id"])
            if order is None:
                continue
            if not _matches(intent, order):          # ajena: ni se adopta ni se cancela
                self._states.activate_exchange_desync(f"orden ajena con id {intent['client_order_id']}")
                sold += sum(f.quantity for f in self._fills(order.client_order_id) if f.side == "SELL")
                continue
            if order.status in OPEN_STATUSES:
                open_orders.append((intent, order))
            fills = self._fills(order.client_order_id)
            for f in fills:
                sold += f.quantity
                self._report_fill(operation_id, order, f, done=sum(x.quantity for x in fills))
        return entry_qty - sold, open_orders

    def _report_fill(self, operation_id: str, order: Order, f, *, done: Decimal) -> None:
        if self._store.fill_reported(f.fill_id):
            return
        payload = dict(client_order_id=order.client_order_id, fill_id=f.fill_id, side="SELL",
                       quantity=str(f.quantity), price=str(f.price), fee_usdt=str(f.fee_usdt))
        if order.order_type == "STOP_LOSS":       # TC-STOP-012(a): slippage real contra la reserva
            slippage = (order.level_price - f.price) / order.level_price
            reserve = RiskConfig().slippage_rate
            payload.update(level_price=str(order.level_price), slippage_rate=str(slippage),
                           slippage_reserve=str(reserve))
            if slippage > reserve:
                self._warn(operation_id, f"stop ejecutado a {f.price}: slippage {slippage} sobre la reserva {reserve}")
        self._event("ORDER_FILLED" if done == order.quantity else "ORDER_PARTIALLY_FILLED",
                    operation_id, **payload)
        self._store.mark_fill_reported(f.fill_id)

    def _exited(self, operation_id: str, open_orders: list, remaining: Decimal) -> str:
        if self._store.get(operation_id)["state"] == "ENTRY_PENDING":
            entry_qty = self._settle_entry(operation_id, Decimal(self._store.protection(operation_id)[0]))
            if entry_qty is None:
                return EXITED
            remaining = self._position(operation_id, entry_qty)[0]
            if remaining > 0:             # se compró más de lo registrado: proteger el resto
                self._dirty.add(operation_id)
                return UNPROTECTED
        if remaining < 0:
            self._states.activate_exchange_desync(f"{operation_id}: vendido {-remaining} BTC más de lo comprado")
            self._review(operation_id, f"SOBREVENTA de {-remaining} BTC")
        if open_orders and not self._cancel_all(operation_id, open_orders):
            return UNPROTECTED
        state = self._store.get(operation_id)["state"]
        if state != "EXIT_PENDING" and not self._to(operation_id, "EXIT_PENDING", "salida ejecutada"):
            return UNPROTECTED
        try:
            self._on_exit(operation_id)
        except Exception as exc:
            self._review(operation_id, f"resultado de la salida no registrado: {type(exc).__name__}")
        return EXITED

    # ------------------------------------------------------------------ colocación y cierre
    def _intent_ids(self, operation_id: str, shape: list) -> list[str]:
        """FEAT-035 (obligación FEAT-033): un envío de resultado incierto (la última intención no
        consta en el exchange) se reutiliza con el MISMO identificador; nunca un id nuevo hasta
        resolverlo. La consulta no verificable lanza _Unverifiable y no se envía nada."""
        recent = self._store.exit_intents(operation_id)[-len(shape):]
        if len(recent) == len(shape) and all(
                i["order_type"] == s[0] and Decimal(i["quantity"]) == s[1]
                and (i["level_price"] is None) == (s[2] is None)
                and (s[2] is None or Decimal(i["level_price"]) == s[2]) for i, s in zip(recent, shape)) \
                and (len(shape) == 1 or (recent[0]["pair_id"] == recent[1]["client_order_id"]
                                         and recent[1]["pair_id"] == recent[0]["client_order_id"])) \
                and all(i["client_order_id"] not in self._rejected and self._get(i["client_order_id"]) is None
                       for i in recent):
            return [i["client_order_id"] for i in recent]
        return self._store.add_exit_intents(operation_id, shape, self._now())

    def _place(self, operation_id: str, quantity: Decimal, level: Decimal, price: Decimal | None,
               *, replaced: bool) -> bool:
        proposal = self._store.get(operation_id)["record"]["proposal"]
        target = proposal.get("take_profit_price")
        shapes = [[("STOP_LOSS", quantity, level)]]
        if target is not None:
            shapes.insert(0, [("STOP_LOSS", quantity, level), ("TAKE_PROFIT", quantity, Decimal(str(target)))])
        tp_failed = False
        for shape in shapes:
            ids = self._intent_ids(operation_id, shape)
            kind = "OCO" if len(shape) == 2 else "STOP_LOSS"
            try:
                self._send(operation_id, kind, ids[0])
            except DuplicateClientOrderId as exc:     # orden ajena: nunca se adopta
                self._states.activate_exchange_desync(f"{operation_id}: identificador duplicado")
                self._failed(operation_id, ids[0], exc)
                return False
            except (OrderRejected, DataUnavailable) as exc:
                self._rejected.update(ids)            # rechazo definitivo: el id no se reutiliza
                if kind != "OCO" or (price is not None and price <= level):
                    self._failed(operation_id, ids[0], exc)
                    return False
                self._event("STOP_ORDER_FAILED", operation_id, client_order_id=ids[0],
                            reason=f"OCO con take-profit rechazada, se intenta stop individual: {exc}")
                tp_failed = True
                continue                  # OCO rechazada: al menos el stop individual
            except Exception as exc:
                if not self._confirmed(operation_id, ids):
                    self._states.activate_exchange_desync(f"{operation_id}: colocación de resultado incierto")
                    self._failed(operation_id, ids[0], exc)
                    return False
            self._event("STOP_ORDER_REPLACED" if replaced else "STOP_ORDER_PLACED", operation_id,
                        client_order_id=ids[0], order_type=kind, quantity=str(quantity), stop_price=str(level))
            if tp_failed:
                self._review(operation_id, f"el TAKE-PROFIT falló (OCO rechazada); el STOP está ACTIVO en {level} "
                                           f"por {quantity} BTC, sin take-profit")
            return True
        return False

    def _confirmed(self, operation_id: str, ids: list[str]) -> bool:
        intents = {i["client_order_id"]: i for i in self._store.exit_intents(operation_id)}
        orders = [(intents[c], self._get(c)) for c in ids]
        return all(o is not None and o.status in OPEN_STATUSES and _matches(i, o) for i, o in orders)

    def _failed(self, operation_id: str, cid: str, exc: Exception) -> None:
        reason = f"{type(exc).__name__}: {exc}"
        self._event("STOP_ORDER_FAILED", operation_id, client_order_id=cid, reason=reason)
        self._review(operation_id, f"STOP_ORDER_FAILED: {reason}")

    def _cancel_all(self, operation_id: str, open_orders: list) -> bool:
        done: set[str] = set()
        for intent, order in open_orders:
            cid = order.client_order_id
            if cid in done:
                continue
            self._store.add_cancel_intent(operation_id, cid, self._now())
            try:
                self._send(operation_id, "CANCEL", cid)
            except Exception as exc:
                current = self._get(cid)
                if current is not None and current.status in OPEN_STATUSES:
                    self._review(operation_id, f"cancelación fallida de {cid}: {type(exc).__name__}")
                    return False
            else:
                self._event("ORDER_CANCELLED", operation_id, client_order_id=cid)
            done.update((cid, intent["pair_id"]))
        return True

    def _close(self, operation_id: str, entry_qty: Decimal, voluntary: str | None = None) -> str:
        """REQ-G-031 (b): EXIT_PENDING persistido antes de vender lo que quede en posición."""
        if self._store.get(operation_id)["state"] == "ENTRY_PENDING":
            entry_qty = self._settle_entry(operation_id, entry_qty)
            if entry_qty is None:
                return UNPROTECTED
        state = self._store.get(operation_id)["state"]
        if state != "EXIT_PENDING" and not self._to(operation_id, "EXIT_PENDING", voluntary or "cierre protector"):
            return UNPROTECTED
        remaining, open_orders = self._position(operation_id, entry_qty)
        if open_orders:
            if not self._cancel_all(operation_id, open_orders):
                return UNPROTECTED
            remaining, open_orders = self._position(operation_id, entry_qty)
        if remaining <= 0:
            return self._exited(operation_id, open_orders, remaining)
        cid = self._intent_ids(operation_id, [("MARKET", remaining, None)])[0]
        try:
            self._send(operation_id, "MARKET", cid)
        except DuplicateClientOrderId:
            self._states.activate_exchange_desync(f"{operation_id}: identificador duplicado")
            self._review(operation_id, "cierre protector no enviado: identificador duplicado")
            return UNPROTECTED
        except (OrderRejected, DataUnavailable) as exc:
            self._rejected.add(cid)
            self._event("ORDER_REJECTED", operation_id, client_order_id=cid, reason=str(exc))
            self._review(operation_id, f"cierre protector rechazado: {exc}")
            return UNPROTECTED
        except Exception as exc:                  # una consulta; nunca se reenvía aquí
            intent = self._store.exit_intents(operation_id)[-1]
            order = self._get(cid)
            if order is None or not _matches(intent, order):
                self._states.activate_exchange_desync(f"{operation_id}: cierre de resultado incierto")
                self._review(operation_id, f"cierre protector incierto: {type(exc).__name__}")
                return UNPROTECTED
        if voluntary:
            self._event("ORDER_SUBMITTED", operation_id, client_order_id=cid, quantity=str(remaining))
        else:
            self._event("PROTECTIVE_CLOSE_SUBMITTED", operation_id, client_order_id=cid, quantity=str(remaining))
            self._review(operation_id, f"cierre protector: venta a mercado de {remaining} BTC")
        remaining, open_orders = self._position(operation_id, entry_qty)
        return self._exited(operation_id, open_orders, remaining) if remaining <= 0 else CLOSE_SUBMITTED

    def _settle_entry(self, operation_id: str, entry_qty: Decimal) -> Decimal | None:
        """DEC-047 punto 2: ENTRY_PENDING → ENTRY_FILLED solo con la compra confirmada terminada
        (un intento de cancelación). Devuelve la cantidad comprada, o None: no se vende."""
        intents = self._store.order_intents(operation_id)
        cid = intents[-1]["client_order_id"] if intents else None

        def terminal() -> Order | None:
            try:
                order = self._get(cid)
            except _Unverifiable:
                return None
            ok = (order is not None and order.status not in OPEN_STATUSES and order.filled_quantity > 0
                  and (order.side, order.order_type, order.quantity)
                  == ("BUY", "MARKET", Decimal(intents[-1]["quantity"])))
            return order if ok else None

        order = None
        if cid is not None:
            order = terminal()
            if order is None:
                self._store.add_cancel_intent(operation_id, cid, self._now())
                try:
                    self._send(operation_id, "CANCEL_ENTRY", cid)
                except Exception as exc:
                    _log.warning("operación %s: cancelación de la compra fallida (%s)",
                                 operation_id, type(exc).__name__)
                order = terminal()
        if order is None:
            self._states.activate_exchange_desync(f"{operation_id}: compra no confirmada como terminada")
            self._review(operation_id, "compra abierta o no verificable: no se vende ni se registra la salida")
            return None
        quantity = max(entry_qty, order.filled_quantity)
        stop = self._store.protection(operation_id)[1]
        self._store.set_protection(operation_id, str(quantity), stop)
        if not self._to(operation_id, "ENTRY_FILLED", f"ejecutado {quantity}"):
            return None
        try:
            self._states.on_position_opened(operation_id, self._authorized_stop(operation_id))
        except Exception as exc:
            self._review(operation_id, f"apertura de posición no registrada: {type(exc).__name__}")
        return quantity

    def _send(self, operation_id: str, action: str, client_order_id: str) -> None:
        """ÚNICA escritura de protección en el exchange; todo sale de la intención persistida."""
        state = self._store.get(operation_id)["state"]
        intents = {i["client_order_id"]: i for i in self._store.exit_intents(operation_id)}
        entry = action == "CANCEL_ENTRY"          # la compra no es una intención de salida
        intent = None if entry else intents[client_order_id]
        if entry and state != "ENTRY_PENDING":
            raise OrderRejected(f"{action} no admitido en {state}")
        if state not in LIVE_STATES or (action == "MARKET" and state != "EXIT_PENDING"):
            raise OrderRejected(f"{action} no admitido en {state}")
        quantity = None if entry else Decimal(intent["quantity"])
        if action in ("CANCEL", "CANCEL_ENTRY"):
            self._exchange.cancel(client_order_id)
        elif action == "MARKET":
            self._exchange.submit_market(client_order_id, "SELL", quantity)
        elif action == "STOP_LOSS":
            self._exchange.submit_stop_loss(client_order_id, quantity, Decimal(intent["level_price"]))
        else:
            target = intents[intent["pair_id"]]
            self._exchange.submit_oco(
                stop_client_order_id=client_order_id, take_profit_client_order_id=intent["pair_id"],
                quantity=quantity, stop_price=Decimal(intent["level_price"]),
                take_profit_price=Decimal(target["level_price"]))

    # ------------------------------------------------------------------ apoyo
    def _price(self) -> Decimal | None:
        try:
            return read_price(self._market, self._svc._clock()).value
        except DataUnavailable:
            return None

    def _now(self) -> str:
        moment: datetime = self._svc._clock()
        return moment.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"

    def _to(self, operation_id: str, state: str, reason: str) -> bool:
        """True si el estado quedó persistido, aunque falle su auditoría."""
        try:
            self._svc.transition(operation_id, state, reason)
        except Exception as exc:
            self._review(operation_id, f"transición a {state}: {type(exc).__name__}")
        return self._store.get(operation_id)["state"] == state

    def _warn(self, operation_id: str, text: str) -> None:
        try:
            self._notify(f"Operación {operation_id}: {text}")
        except Exception as exc:
            _log.error("operación %s: aviso fallido (%s)", operation_id, type(exc).__name__)

    def _review(self, operation_id: str, reason: str) -> None:
        """Aviso y MANUAL_REVIEW; ninguno de los dos puede interrumpir la protección."""
        self._warn(operation_id, reason)
        try:
            self._states.on_failure_with_preserved_state(
                operation_id, self._store.get(operation_id)["state"], reason)
        except Exception as exc:
            _log.critical("operación %s: MANUAL_REVIEW no registrado (%s)", operation_id, type(exc).__name__)

    def _event(self, mtype: str, operation_id: str, **payload) -> None:
        try:
            self._svc._emit(mtype, self._store.get(operation_id)["record"],
                            dict(payload, operation_id=operation_id))
        except Exception as exc:
            self._review(operation_id, f"auditoría de {mtype} fallida: {type(exc).__name__}")

    def _audit_rejected_stop(self, op: dict, current: Decimal, requested,
                             reason: str = "el stop solo puede subir") -> None:
        states = self._states.states()
        self._svc._audit.append(make_event(
            event_type="STOP_LOSS_MODIFICATION", correlation_id=op["record"]["proposal"]["correlation_id"],
            causation_id=None, timestamp_utc=self._now(),
            inputs={"current_stop": str(current), "requested_stop": str(requested)},
            formula="P_stop_nuevo > P_stop_vigente (B.6, INV-009)", result={"accepted": False},
            state_before=states, state_after=states, account_source=None, operation_id=op["operation_id"],
            decision="REJECTED", reason=reason))
