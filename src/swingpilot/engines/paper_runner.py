"""Proceso Paper continuo (FEAT-036 PARTE A; AC-036-1, AC-036-5; obligaciones FEAT-029/032..035).

Composición única de PAPER y planificador: UN proceso mutador (candado `ProcessLock` tomado antes de
abrir ningún almacén y compartido por todos los escritores), UN RiskStateMachine, UN OperationService,
todo en el hilo del candado. Arranque: `RecoveryEngine.startup()` y solo después `ProductionCycle`;
el modo seguro lo levanta únicamente el propietario con /confirm_startup (Telegram no es autoridad:
este módulo NUNCA llama `confirm_startup`). Reinicio automático (`supervise`): cada reinicio
reconstruye todo, vuelve a conciliar y deja el modo seguro activo.

Heartbeat: archivo local con marca de tiempo y estado grueso; sin saldos ni credenciales.
Solo fuentes públicas de mercado y el exchange simulado: ningún endpoint privado de Binance
(`public_only_guard` lo impide también a nivel de proceso). Sin red ni Telegram reales en pruebas:
transporte, fuentes y reloj se inyectan.
"""
from __future__ import annotations

import contextlib
import json
import logging
import os
import socket
import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from swingpilot.execution.engine import EntryBlocked, EntryEngine
from swingpilot.execution.exits import ExitEngine
from swingpilot.execution.lock import ProcessLock, ProcessLockHeld
from swingpilot.execution.protection import ProtectionEngine
from swingpilot.execution.recovery import RecoveryEngine
from swingpilot.engines.production import ProductionCycle
from swingpilot.fiscal.ledger import FiscalLedger
from swingpilot.operations import GateRejected, OperationService, OperationStore
from swingpilot.paper.account import PaperAccountProvider, build_paper_risk_manager
from swingpilot.paper.exchange import SimulatedExchange
from swingpilot.risk import RiskConfig
from swingpilot.risk.states import RiskStateMachine
from swingpilot.telegram.bot import TelegramBot, _accepts_authorization_id, analysis_from_store

_log = logging.getLogger(__name__)
PUBLIC_HOSTS = frozenset({"data-api.binance.vision"})
MAX_UPDATE_FAILURES = 3


# ---------------------------------------------------------------- guarda de proceso (AC-036-5)
@contextlib.contextmanager
def public_only_guard(extra_allowed: frozenset[str] = frozenset()):
    """Mientras esté activa, resolver cualquier host de Binance distinto del público de datos falla.
    Defensa en profundidad: Paper no tiene credenciales ni endpoint privado que alcanzar."""
    real = socket.getaddrinfo
    allowed = PUBLIC_HOSTS | extra_allowed

    def guarded(host, *args, **kwargs):
        name = host.decode() if isinstance(host, bytes) else str(host)
        if "binance" in name.lower() and name.lower() not in allowed:
            raise PermissionError(f"Paper no accede a endpoints privados de Binance: {name}")
        return real(host, *args, **kwargs)

    socket.getaddrinfo = guarded
    try:
        yield
    finally:
        socket.getaddrinfo = real


# ---------------------------------------------------------------- heartbeat
class Heartbeat:
    """Solo `timestamp_utc`, `state` e `iteration`. Escritura atómica; un fallo no detiene el proceso."""

    def __init__(self, path: str | Path, clock: Callable[[], datetime]):
        self._path, self._clock = Path(path), clock

    def beat(self, state: str, iteration: int) -> None:
        body = {"timestamp_utc": self._clock().strftime("%Y-%m-%dT%H:%M:%SZ"), "state": state,
                "iteration": iteration}
        tmp = self._path.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(body, sort_keys=True))
            os.replace(tmp, self._path)
        except OSError as exc:
            _log.error("heartbeat no escrito (%s)", type(exc).__name__)


class _Notify:
    """Aviso al propietario ligado después de construir el bot (que necesita a los motores)."""

    def __init__(self):
        self._bot = None

    def bind(self, bot) -> None:
        self._bot = bot

    def __call__(self, text: str) -> None:
        if self._bot is None:
            raise RuntimeError("aviso sin bot cableado")
        self._bot.notify_owner(text)


# ---------------------------------------------------------------- composición
@dataclass
class PaperRuntime:
    lock: ProcessLock
    service: OperationService
    states: RiskStateMachine
    exchange: SimulatedExchange
    bot: TelegramBot
    exits: ExitEngine
    ledger: FiscalLedger
    protection: ProtectionEngine
    entry: EntryEngine
    recovery: RecoveryEngine
    production: ProductionCycle
    heartbeat: Heartbeat
    clock: Callable[[], datetime]
    cycle_input: Callable[[], dict | None] | None = None
    update_source: Callable[[], list] | None = None
    iteration: int = 0
    degraded: bool = False
    started: bool = False
    _rejected: set = field(default_factory=set)
    _failures: dict = field(default_factory=dict)     # update_id → fallos de tratamiento (en memoria)
    _step_alerts: set = field(default_factory=set)    # pasos con un fallo ya avisado

    def start(self) -> dict:
        """Reconciliación de arranque; el modo seguro NO se levanta aquí (lo confirma el propietario)."""
        self.lock.check_thread()
        report = self.recovery.startup()
        self.production.startup()
        self.started = True
        self.heartbeat.beat(self._state(), self.iteration)
        return report

    def run_once(self) -> None:
        """Una vuelta: actualizaciones de Telegram (hilo del candado), reconciliar antes, tick, ciclo de decisión (si hay entrada), entradas autorizadas,
        reconciliar después, tick de recuperación. Un fallo no detiene el bucle: queda DEGRADED."""
        self.lock.check_thread()
        if not self.started:
            raise RuntimeError("start() no fue llamado (Fail-Closed)")
        self.degraded = False
        self._step(self._poll_updates)
        pre_ok = self._step(lambda: self.recovery.reconcile("BEFORE_CYCLE")) is True
        self._step(self.production.tick)
        if pre_ok:      # Fail-Closed: sin reconciliación previa correcta no hay decisión ni entrada
            self._step(self._decide)
            self._step(self._execute_authorized)
        else:
            _log.warning("reconciliación previa no correcta: sin decisión ni entradas en esta vuelta")
        self._step(lambda: self.recovery.reconcile("AFTER_CYCLE"))
        self._step(self.recovery.tick)
        self.iteration += 1
        self.heartbeat.beat(self._state(), self.iteration)

    def run_forever(self, stop: threading.Event, interval: float, sleep: Callable[[float], None] | None = None,
                    max_iterations: int | None = None) -> None:
        wait = sleep or stop.wait
        done = 0
        while not stop.is_set() and (max_iterations is None or done < max_iterations):
            self.run_once()
            done += 1
            wait(interval)
        with contextlib.suppress(Exception):
            self.heartbeat.beat("STOPPED", self.iteration)

    def close(self) -> None:
        for closer in (self.bot.close, self.entry.close, self.exchange.close, self.ledger.close, self.service.store.close, self.states.close):
            with contextlib.suppress(Exception):
                closer()
        self.lock.close()

    # ---- apoyo
    def _decide(self) -> None:
        if self.cycle_input is None:
            return
        market_input = self.cycle_input()
        if market_input is not None:
            # el estado de régimen del ciclo anterior se propaga al siguiente (AC-036-2)
            self.production.run_cycle(market_input, regime_state=self.production.last_regime_state)

    def _execute_authorized(self) -> None:
        """Operaciones AUTHORIZED → motor de entrada (única ruta de envío; la puerta lo re-verifica).
        Defensa en profundidad (FEAT-037 OBS-1): con una causa de bloqueo de recuperación pendiente no se envía nada."""
        if self.recovery.blocking_cause is not None:
            return
        for op_id in self.service.store.in_states(("AUTHORIZED",)):
            try:
                self.entry.execute_entry(op_id)
            except EntryBlocked as exc:
                _log.info("entrada %s no enviada: %s", op_id, exc)
            except GateRejected as exc:            # por operación: las demás siguen; avisa una sola vez
                if op_id not in self._rejected:
                    self._rejected.add(op_id)
                    _log.warning("entrada %s rechazada por la puerta (%s)", op_id, exc.kind)
                    with contextlib.suppress(Exception):
                        self.bot.notify_owner(f"Entrada {op_id} rechazada por la puerta ({exc.kind}); no se envió.")

    def _poll_updates(self) -> None:
        """Entrada de Telegram: cada actualización pasa por el bot real (el remitente lo valida el bot)."""
        if self.update_source is None:
            return
        for update in self.update_source() or []:
            uid = update.get("update_id") if isinstance(update, dict) else None
            try:
                self.bot.handle_update(update)
            except Exception as exc:
                if type(uid) is not int:
                    raise
                n = self._failures[uid] = self._failures.get(uid, 0) + 1
                if n < MAX_UPDATE_FAILURES:
                    raise                    # el iterador no avanza: el offset no pasa de esta actualización (se reentrega)
                # 3.er fallo: se confirma SIN acción (el iterador sigue y el resto del lote fluye)
                del self._failures[uid]
                _log.error("actualización %d descartada tras %d fallos (%s)", uid, n, type(exc).__name__)
                with contextlib.suppress(Exception):
                    self.service.record_rejected_command("UPDATE_DISCARDED", "UPDATE_FAILED_REPEATEDLY",
                                                         {"update_id": uid, "failures": n})
                with contextlib.suppress(Exception):
                    self.bot.notify_owner(f"actualización {uid} descartada tras {n} fallos; reenvía el comando")
            else:
                self._failures.pop(uid, None)

    def _step(self, fn: Callable[[], object]) -> object:
        key = (getattr(fn, "__name__", ""), getattr(getattr(fn, "__code__", None), "co_firstlineno", 0))
        try:
            result = fn()
        except Exception as exc:                 # INV-012: el bucle sigue; el fallo es visible
            self.degraded = True
            _log.error("paso del ciclo fallido (%s)", type(exc).__name__)
            alert = (key, type(exc).__name__)
            if alert not in self._step_alerts:   # un solo aviso por causa mientras se repita
                self._step_alerts.add(alert)
                with contextlib.suppress(Exception):
                    self.bot.notify_owner(f"Ciclo Paper: paso fallido ({type(exc).__name__}); se reintenta.")
            return None
        self._step_alerts = {a for a in self._step_alerts if a[0] != key}
        return result

    def _state(self) -> str:
        if self.degraded:
            return "DEGRADED"
        return "SAFE_MODE" if self.states.safe_mode else "RUNNING"


def build_paper_runtime(*, data_dir: str | Path, owner_id: str, chat_id: str, clock: Callable[[], datetime],
                        sources, transport, audit_store, message_store, orchestrator, analysis_lookup=None,
                        config: RiskConfig | None = None, decision_cycle=None,
                        cycle_input: Callable[[], dict | None] | None = None, ai_stack=None,
                        update_source: Callable[[], list] | None = None,
                        evidence_provider=None) -> PaperRuntime:
    """`sources`: PublicMarketSources (o doble): MarketPort + `closed_candles` + `fx_usdt_mxn_at`.
    `transport`: transporte de Telegram (falso/inyectable). El candado se toma primero y se libera
    si la construcción falla. Sin decision_cycle el ciclo de decisión no corre (estrategia sin fixture)."""
    if not callable(clock):                          # antes del candado y de cualquier archivo (FEAT-043)
        raise TypeError("clock debe ser un invocable que devuelva la hora")
    if analysis_lookup is None:                      # por defecto: análisis ligado a la aprobación (AC-036-2)
        analysis_lookup = analysis_from_store(message_store)
    elif not _accepts_authorization_id(analysis_lookup):
        raise ValueError("analysis_lookup debe aceptar authorization_id (posicional, solo-por-nombre o **kwargs): "
                         "sin él la ligadura análisis↔aprobación se perdería en silencio")
    if decision_cycle is not None:                   # operación: ninguna estrategia de fixtures (AC-036-4)
        from swingpilot.engines.strategy import select_strategies
        select_strategies("PAPER", decision_cycle.strategy.strategies)
    if evidence_provider is not None:                # AC-036-2: ET-10 del StrategyEngine; sin él, UNDETERMINABLE
        if decision_cycle is None:
            raise ValueError("evidence_provider sin decision_cycle: no hay StrategyEngine al que pasarlo")
        decision_cycle.strategy.evidence_provider = evidence_provider
    data = Path(data_dir)
    lock = ProcessLock(data / "swingpilot.process.lock")      # ProcessLockHeld si hay otro proceso
    opened = []
    try:
        states = RiskStateMachine(data / "state.db", audit_store=audit_store, clock=clock, owner_id=owner_id)
        opened.append(states)
        store = OperationStore(data / "operations.db")
        opened.append(store)
        exchange = SimulatedExchange(data / "paper_exchange.db", market=sources, run_mode="PAPER",
                                     config=config or RiskConfig(), clock=clock)
        opened.append(exchange)
        account = PaperAccountProvider(exchange, sources, audit_store, clock)

        def rm_factory(view):
            return build_paper_risk_manager(exchange, sources, audit_store, clock=clock, lock_set=states,
                                            operation_store=view, monthly_state=states)

        service = OperationService(store=store, risk_manager_factory=rm_factory, risk_states=states,
                                   audit_store=audit_store, message_store=message_store, clock=clock,
                                   owner_id=owner_id, run_mode="PAPER")
        notify = _Notify()
        ledger = FiscalLedger(data / "paper_ledger.db", kind="PAPER")
        exits = ExitEngine(service=service, exchange=exchange, market=sources, account_provider=account,
                           ledger=ledger, fx_at=sources.fx_usdt_mxn_at, notify=notify)
        protection = ProtectionEngine(service=service, exchange=exchange, market=sources, notify=notify,
                                      on_exit_filled=exits.on_exit_filled)
        exits.bind(protection)
        entry = EntryEngine(service=service, exchange=exchange, market=sources, account_provider=account,
                            on_entry_filled=protection.on_entry_filled, notify=notify,
                            on_equity_changed=exits.update_equity, process_lock=lock)
        bot = TelegramBot(service=service, transport=transport, owner_user_id=owner_id, chat_id=chat_id,
                          outbox_path=data / "telegram_outbox.db", analysis_lookup=analysis_lookup,
                          exit_engine=exits)
        notify.bind(bot)
        if hasattr(transport, "set_alert"):
            transport.set_alert(bot.notify_owner)      # FEAT-038: fallo al persistir el offset → un aviso
        recovery = RecoveryEngine(service=service, exchange=exchange, entry_engine=entry,
                                  protection=protection, exits=exits, candles=sources, notify=notify)
        service.wire_bot(bot)
        if ai_stack is not None:
            from swingpilot.telegram.bot import budget_warning_notifier
            ai_stack.budget.wire_on_warning(budget_warning_notifier(ai_stack.store, bot))
        production = ProductionCycle(service=service, bot=bot, orchestrator=orchestrator,
                                     account_provider=account, risk_states=states, messages=message_store,
                                     clock=clock, decision_cycle=decision_cycle)
    except BaseException:
        for resource in reversed(opened):
            with contextlib.suppress(Exception):
                resource.close()
        lock.close()
        raise
    return PaperRuntime(lock=lock, service=service, states=states, exchange=exchange, bot=bot, exits=exits, ledger=ledger,
                        protection=protection, entry=entry, recovery=recovery, production=production,
                        heartbeat=Heartbeat(data / "heartbeat.json", clock), clock=clock,
                        cycle_input=cycle_input,
                        update_source=update_source or getattr(transport, "get_updates", None))


def supervise(factory: Callable[[], PaperRuntime], stop: threading.Event, *, interval: float = 30.0,
              max_restarts: int = 5, backoff: float = 5.0, sleep: Callable[[float], None] | None = None,
              max_iterations: int | None = None) -> int:
    """Reinicio automático: si el runtime falla, se cierra todo (candado incluido) y se reconstruye
    (recuperación + modo seguro de nuevo). Devuelve el número de reinicios. `ProcessLockHeld` no se
    reintenta (otro proceso es el mutador). Tras `max_restarts` fallos seguidos, se relanza el error."""
    wait = sleep or stop.wait
    with public_only_guard():
        restarts = failures = 0
        while not stop.is_set():
            runtime = None
            try:
                runtime = factory()
                runtime.start()
                failures = 0
                runtime.run_forever(stop, interval, sleep, max_iterations)
                return restarts
            except ProcessLockHeld:
                raise
            except Exception as exc:
                failures += 1
                restarts += 1
                _log.error("proceso Paper caído (%s); reinicio %d/%d", type(exc).__name__, failures, max_restarts)
                if failures > max_restarts:
                    raise
                wait(backoff * failures)
            finally:
                if runtime is not None:
                    runtime.close()
    return restarts


def main(argv: list[str] | None = None) -> int:
    """Delega en la CLI Paper (FEAT-037); ya no es un stub."""
    from swingpilot.engines.paper_cli import main as cli_main
    return cli_main(argv)


if __name__ == "__main__":          # pragma: no cover
    raise SystemExit(main())
