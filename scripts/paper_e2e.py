#!/usr/bin/env python3
"""Corrida E2E de Paper (FEAT-044; DEC-069): datos públicos reales y Telegram LOCAL. SINTÉTICO.

Uso (corrida real, solo tras autorización/QA):
  .venv/bin/python scripts/paper_e2e.py --allow-network --data-dir <dir> --out-dir <dir> --duration 10800
Un lanzamiento admite como máximo 3 h a 30 s (tope de GET); una corrida mayor se reparte en varios.
Detener: Ctrl+C o SIGTERM. Relanzar: la misma orden (mismo --data-dir), con la duración restante.
Órdenes del propietario ficticio (con el proceso ya en marcha):
  echo /confirm_startup >> <out-dir>/telegram_commands.txt
Códigos: 0 terminó por duración o señal; 1 el proceso Paper falló (informe escrito); 2 uso/configuración.
No lee `.env`, no usa credenciales, LLM ni bot real, y no envía órdenes a ningún exchange real.

Con --inject-proposal (AC-044-5; DEC-070) inyecta UNA propuesta de prueba por directorio de datos, solo tras
/confirm_startup: excepción de un solo uso a DEC-044 Q58, propia de esta corrida. Risk Manager, aprobación y
puerta de ejecución son los reales; el Risk Analyst es un cliente falso (SINTÉTICO) y la aprobación, simulada.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import logging
import math
import os
import signal
import sys
import threading
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from swingpilot.ai import AIOrchestrator, AIProviderAdapter  # noqa: E402
from swingpilot.audit import EventStore  # noqa: E402
from swingpilot.audit.event_store import RiskAuditStore  # noqa: E402
from swingpilot.contracts import new_message  # noqa: E402
from swingpilot.engines import paper_runner as R  # noqa: E402
from swingpilot.market_data.binance_public import (  # noqa: E402
    _ALLOWED_PATHS, BinancePublicClient, _urllib_transport)
from swingpilot.market_data.fx_frequency import HARD_MAX_REQUESTS, GuardedTransport  # noqa: E402
from swingpilot.operations.store import ALLOWED, TERMINAL  # noqa: E402
from swingpilot.market_data.public_sources import PublicMarketSources  # noqa: E402
from swingpilot.paper import account  # noqa: E402
from swingpilot.paper.market import read_price  # noqa: E402
from swingpilot.security.credentials import Secret  # noqa: E402
from swingpilot.telegram import transport as T  # noqa: E402

REPORT_SCHEMA = "swingpilot.paper_e2e_report/1"
LOCAL_HOST = "127.0.0.1"
OWNER_ID = "900000001"                       # propietario ficticio; chat privado = mismo id
FAKE_TOKEN = "000000:E2E-TOKEN-FICTICIO"
HTTP_TIMEOUT_S = 10.0
GETS_PER_ITERATION, GETS_FIXED = 12, 200
MAX_GETS = 4520                              # tope duro por lanzamiento: 3 h a 30 s
MAX_DURATION_S = 26 * 3600


STRATEGY_ID, STRATEGY_VERSION = "SINTETICO-G5-P3", "0.0.0-sintetico"
STUB_MODEL = "stub-sintetico"
ZONE_PCT, STOP_PCT, TARGET_PCT = Decimal("0.005"), Decimal("0.02"), Decimal("0.04")   # fijos
TICK = Decimal("0.01")


class SyntheticRiskAnalyst:
    """Cliente LLM FALSO (sin red, sin presupuesto): una evaluación fija y rotulada SINTÉTICO."""

    def __init__(self):
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **_request):
        note = ["SINTÉTICO: evaluación de prueba, no la produjo ningún modelo"]
        body = {"sources": ["SINTÉTICO"], "missing_data": [], "status": "COMPLETED", "advisory_only": True,
                "hidden_risks": note, "entry_stop_target_inconsistencies": note, "external_event_exposure": note,
                "operational_data_risks": note, "challenged_assumptions": note}
        return SimpleNamespace(
            model=STUB_MODEL, stop_reason="end_turn",
            content=[SimpleNamespace(type="text", text=json.dumps(body, ensure_ascii=False))],
            usage=SimpleNamespace(input_tokens=0, output_tokens=0))


def build_proposal(price: Decimal, now: datetime) -> dict:
    """Mensaje TRADE_PROPOSAL sintético sobre el precio real leído."""
    def at(factor):
        return float((price * factor).quantize(TICK))

    stop = at(1 - STOP_PCT)
    ids = [str(uuid.uuid4()) for _ in range(5)]
    proposal = {
        "proposal_id": ids[0], "correlation_id": ids[1], "schema_version": "1.1.0", "timestamp_utc": _iso(now),
        "asset": "BTC/USDT", "direction": "LONG", "entry_price_target": at(1), "stop_loss_price": stop,
        "strategy_id": STRATEGY_ID, "strategy_version": STRATEGY_VERSION,
        "exit_mechanism": {"type": "STOP_LOSS", "trigger_condition": f"precio <= {stop}",
                           "execution_method": "STOP_LOSS simulado",
                           "failure_procedure": "STOP_ORDER_FAILED + Fail-Closed"},
        "source_candidate_id": ids[2], "source_candidate_message_id": ids[3], "synthesis_analysis_id": ids[4],
        "entry_zone": {"min": at(1 - ZONE_PCT), "max": at(1 + ZONE_PCT)}, "take_profit_price": at(1 + TARGET_PCT)}
    return new_message(source="decision_synthesis", destination="risk_manager", message_type="TRADE_PROPOSAL",
                       data_timestamp_utc=proposal["timestamp_utc"], timeframe="H4", payload=proposal,
                       status="COMPLETED", correlation_id=proposal["correlation_id"])


def _iso(ts: datetime) -> str:
    return ts.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _write_atomic(path: Path, body: dict, *, durable: bool = False) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        fh.write(json.dumps(body, indent=2, sort_keys=True, allow_nan=False) + "\n")
        if durable:
            fh.flush()
            os.fsync(fh.fileno())
    os.replace(tmp, path)
    if durable:                                              # el renombrado también
        fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


class RunGuard(GuardedTransport):
    """Misma guarda GET de solo lectura, con un tope propio (1..MAX_GETS) para la duración pedida. El tope de
    las guardas existentes no cambia."""

    def __init__(self, inner, max_requests: int):
        if type(max_requests) is not int or not 1 <= max_requests <= MAX_GETS:
            raise ValueError(f"max_requests fuera de rango 1..{MAX_GETS}")
        super().__init__(inner, HARD_MAX_REQUESTS, endpoints=_ALLOWED_PATHS)
        self.max_requests = max_requests


def request_cap(duration: float, interval: float) -> int:
    return math.ceil(duration / interval) * GETS_PER_ITERATION + GETS_FIXED


def check_local_url(url: str) -> str:
    """Único destino admitido para Telegram: http://127.0.0.1:<puerto>, sin nada más."""
    u = urlsplit(url)
    if u.scheme != "http" or u.hostname != LOCAL_HOST or u.port is None or u.netloc != f"{LOCAL_HOST}:{u.port}" \
            or u.path or u.query or u.fragment:
        raise ValueError("el destino de Telegram no es local (127.0.0.1)")
    return url


class LocalTelegram:
    """Servidor mínimo de la Bot API en 127.0.0.1. `update_id` y `message_id` crecen entre lanzamientos
    (`state_path`, en el directorio de datos). Las órdenes del propietario ficticio se leen de `commands`;
    solo valen las líneas añadidas después del arranque (nunca se repite una orden anterior)."""

    def __init__(self, commands: Path, log: Path, port: int = 0):
        self._commands, self._log = commands, log
        self._pos = commands.stat().st_size if commands.exists() else 0
        self._lock = threading.Lock()
        self._pending: list[dict] = []
        self._state_path: Path | None = None
        self.state: dict = {}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):                       # la ruta lleva el token: nada se registra
                pass

            def do_POST(self):
                prefix = f"/bot{FAKE_TOKEN}/"
                try:
                    body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
                    if not self.path.startswith(prefix):
                        raise ValueError("ruta")
                    result = outer._handle(self.path[len(prefix):], body)
                    code, answer = 200, {"ok": True, "result": result}
                except Exception:                               # noqa: BLE001
                    code, answer = 400, {"ok": False}
                data = json.dumps(answer).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self._server = ThreadingHTTPServer((LOCAL_HOST, port), Handler)
        self.url = f"http://{LOCAL_HOST}:{self._server.server_address[1]}"
        threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def attach(self, state_path: Path) -> int:
        """Carga los contadores (con el candado de datos ya tomado) y devuelve el número de lanzamiento."""
        with self._lock:
            if self._state_path is None:
                self._state_path = state_path
                self.state = (json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists()
                              else {"launches": 0, "next_update_id": 1, "next_message_id": 1})
                self.state["launches"] += 1
                _write_atomic(state_path, self.state, durable=True)
            return self.state["launches"]

    def _next(self, key: str) -> int:
        value = self.state[key]
        self.state[key] = value + 1
        _write_atomic(self._state_path, self.state, durable=True)
        return value

    def push(self, text: str) -> None:
        """Mensaje del propietario ficticio, fechado en el momento de enviarlo."""
        with self._lock:
            self._push(text)

    def push_button(self, data: str, message_id: str) -> None:
        """Pulsación de un botón por el propietario ficticio (aprobación SIMULADA)."""
        who = {"id": int(OWNER_ID)}
        with self._lock:
            update_id = self._next("next_update_id")
            self._pending.append({"update_id": update_id, "callback_query": {
                "id": str(update_id), "from": who, "data": data,
                "message": {"message_id": int(message_id), "chat": who}}})
            self._record("propietario_simulado", f"[botón] {data}")

    def save_state(self, key: str, value) -> None:
        with self._lock:
            self.state[key] = value
            _write_atomic(self._state_path, self.state, durable=True)

    def _push(self, text: str) -> None:
        who = {"id": int(OWNER_ID)}
        self._pending.append({"update_id": self._next("next_update_id"), "message": {
            "message_id": self._next("next_message_id"), "from": who, "chat": who,
            "date": int(_now().timestamp()), "text": text}})
        self._record("propietario_simulado", text)

    def _record(self, who: str, text: str) -> None:
        with self._log.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"utc": _iso(_now()), "from": who, "text": text}, ensure_ascii=False) + "\n")

    def _read_commands(self) -> None:
        if not self._commands.exists():
            return
        with self._commands.open("rb") as fh:
            fh.seek(self._pos)
            data = fh.read()
        complete = data[:data.rfind(b"\n") + 1]
        self._pos += len(complete)
        for line in complete.decode("utf-8", "replace").splitlines():
            if line.strip():
                self._push(line.strip())

    def _handle(self, method: str, body: dict):
        with self._lock:
            if method == "getUpdates":
                self._read_commands()
                offset = body.get("offset", 0)
                self._pending = [u for u in self._pending if u["update_id"] >= offset]
                return list(self._pending)
            if method == "sendMessage":
                self._record("bot", body["text"])
                return {"message_id": self._next("next_message_id")}
            if method == "editMessageReplyMarkup":
                return True
            raise ValueError("método")

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


class _Errors(logging.Handler):
    """Avisos y errores de `swingpilot` por texto (el código solo registra tipos de excepción)."""

    def __init__(self):
        super().__init__(logging.WARNING)
        self.total, self.by_message = 0, {}

    def emit(self, record):
        self.total += 1
        key = f"{record.levelname} {record.name}: {record.getMessage()}"[:300]
        if key in self.by_message or len(self.by_message) < 200:
            self.by_message[key] = self.by_message.get(key, 0) + 1


class Run:
    """Estado observado de un lanzamiento y su informe (se reescribe en cada latido: una caída lo conserva)."""

    def __init__(self, path: Path, guard: RunGuard, sources, telegram: LocalTelegram, *, real_market: bool,
                 params: dict, on_iteration=None, inject: bool = False):
        self.path, self.guard, self.sources, self.telegram = path, guard, sources, telegram
        self.on_iteration = on_iteration            # punto de enganche de las pruebas
        self.inject = inject
        self.errors = _Errors()
        self.runtime = None
        self.factory_calls = 0
        self._candles: set = set()
        self._since = _now() - timedelta(minutes=2)
        self.report = {
            "schema": REPORT_SCHEMA, "classification": "SINTÉTICO", "parameters": params,
            "items": {
                "mercado": "REAL: GET públicos de solo lectura" if real_market else "SINTÉTICO: transporte inyectado",
                "telegram": "SINTÉTICO: servidor local en 127.0.0.1, token ficticio",
                "propietario": "SINTÉTICO: propietario ficticio", "cuenta_y_exchange": "SINTÉTICO: simulados",
                "llm": "AUSENTE: sin ciclo de decisión", "propuesta": "NO INYECTADA",
                "risk_analyst": f"SINTÉTICO: cliente falso ({STUB_MODEL})" if inject else "AUSENTE",
                "aprobacion": "SIMULADA: propietario ficticio" if inject else "NO HAY"},
            "proposal": None,
            "start_utc": _iso(_now()), "end_utc": None, "finished": False, "launch": None,
            "iterations": 0, "heartbeats": {"count": 0, "by_state": {}, "last_utc": None},
            "closed_candles": {"count": 0, "first_open_utc": None, "last_open_utc": None, "read_failures": 0},
            "startups": [], "safe_mode_released_utc": None, "restarts": {"relaunches": 0, "internal": 0},
            "requests": {}, "errors": {}, "outcome": None}

    def save(self) -> None:
        self.report["requests"] = {"gets": self.guard.requests, "cap": self.guard.max_requests,
                                   "cap_hit": self.guard.cap_hit, "blocked_http_code": self.guard.limited_code}
        self.report["restarts"]["internal"] = max(self.factory_calls - 1, 0)
        self.report["errors"] = {"total": self.errors.total, "by_message": self.errors.by_message}
        _write_atomic(self.path, self.report)

    def started(self, startup: dict) -> None:
        if self.runtime.states.safe_mode:                # un reinicio interno vuelve a modo seguro
            self.report["safe_mode_released_utc"] = None
        self.report["startups"].append({"utc": _iso(_now()), "safe_mode": self.runtime.states.safe_mode,
                                        "reconciliation_failures": [str(f) for f in startup.get("failures", [])]})
        self.save()

    def _maybe_inject(self) -> None:
        """Solo con el arranque confirmado y sin causa de recuperación; una vez por directorio de datos.
        La marca se persiste ANTES de procesar: una caída o un rechazo nunca producen un segundo intento."""
        rt = self.runtime
        if (not self.inject or "injection" in self.telegram.state or rt.states.safe_mode or rt.degraded
                or rt.recovery.blocking_cause is not None):
            return
        store = rt.service.store
        if any(store.get(o)["record"]["proposal"].get("strategy_id") == STRATEGY_ID
               for o in store.in_states(set(ALLOWED) | set(TERMINAL))):      # marca perdida: tampoco se repite
            self.inject = False
            self.report["items"]["propuesta"] = "NO INYECTADA: el directorio ya tiene una operación de prueba"
            logging.getLogger("swingpilot.paper_e2e").warning("inyección rechazada: ya hay una operación de prueba")
            return
        try:
            price = read_price(self.sources, _now).value       # vencido o ausente: no se inyecta aún
        except Exception as exc:                    # noqa: BLE001
            logging.getLogger("swingpilot.paper_e2e").warning("sin precio para inyectar (%s)", type(exc).__name__)
            return
        message = build_proposal(price, _now())
        record = {"injected_utc": _iso(_now()), "classification": "SINTÉTICO", "price_btc_usdt": str(price),
                  "proposal": message["payload"], "operation_id": None, "state": None, "reason": None,
                  "approval": None}
        self.telegram.save_state("injection", record)
        try:
            op = rt.production.process_proposal(message)
            record.update(operation_id=op["operation_id"], state=op["state"])
            if op["state"] == "AWAITING_AUTH":
                ref = op["record"]["auth_request"]["authorization_reference"]
                self.telegram.push_button(f"A:{op['operation_id']}", ref)
                record["approval"] = f"SIMULADA {_iso(_now())}"
        except Exception as exc:                    # noqa: BLE001  resultado válido; sin reintento
            record["reason"] = f"error: {type(exc).__name__}"
            logging.getLogger("swingpilot.paper_e2e").warning("inyección fallida (%s)", type(exc).__name__)
        self.telegram.save_state("injection", record)

    def _track_proposal(self) -> None:
        record = self.telegram.state.get("injection")
        if record is None:
            return
        if record["operation_id"] is not None:
            op = self.runtime.service.store.get(op_id := record["operation_id"])
            if op is not None:
                history = self.report["proposal"] or {}
                states = history.get("states_seen", []) if history.get("operation_id") == op_id else []
                if not states or states[-1] != op["state"]:
                    states = states + [op["state"]]
                rejection = (op["record"].get("risk_rejection") or {}).get("reasons")
                record = dict(record, state=op["state"], states_seen=states,
                              reason=rejection or record["reason"])
        self.report["proposal"] = record
        self.report["items"]["propuesta"] = "SINTÉTICO: inyectada por el lanzador"

    def _observe_candles(self) -> None:
        out = self.report["closed_candles"]
        try:
            for candle in self.sources.closed_candles(self._since):
                self._candles.add(candle.open_utc)
                self._since = max(self._since, candle.open_utc)
        except Exception as exc:                    # noqa: BLE001  se cuenta; nunca se inventa una vela
            out["read_failures"] += 1
            logging.getLogger("swingpilot.paper_e2e").warning("velas no leídas (%s)", type(exc).__name__)
        if self._candles:
            out.update(count=len(self._candles), first_open_utc=_iso(min(self._candles)),
                       last_open_utc=_iso(max(self._candles)))

    def beat(self, state: str, iteration: int) -> None:
        beats = self.report["heartbeats"]
        beats["count"] += 1
        beats["by_state"][state] = beats["by_state"].get(state, 0) + 1
        beats["last_utc"] = _iso(_now())
        if state != "STOPPED":
            if self.runtime.states.safe_mode:          # también en el latido de un reinicio interno
                self.report["safe_mode_released_utc"] = None
            if iteration:
                self.report["iterations"] += 1
                self._observe_candles()
                if not self.runtime.states.safe_mode and self.report["safe_mode_released_utc"] is None:
                    self.report["safe_mode_released_utc"] = _iso(_now())
                self._maybe_inject()
            self._track_proposal()
            if self.on_iteration is not None:
                self.on_iteration(self)
        self.save()


class _Beats:
    def __init__(self, inner, run: Run):
        self._inner, self._run = inner, run

    def beat(self, state: str, iteration: int) -> None:
        self._inner.beat(state, iteration)
        self._run.beat(state, iteration)


def _factory(run: Run, data: Path):
    def build():
        run.factory_calls += 1
        audit = RiskAuditStore(data / "audit.db")
        messages = EventStore(data / "messages.db")
        orchestrator = None
        if run.inject:      # cliente explícito y verdadero: con uno falsy el adaptador crearía uno real
            orchestrator = AIOrchestrator(AIProviderAdapter(client=SyntheticRiskAnalyst()), messages)
        runtime = R.build_paper_runtime(
            data_dir=data, owner_id=OWNER_ID, chat_id=OWNER_ID, clock=_now, sources=run.sources,
            transport=T.HttpTelegramTransport(Secret(FAKE_TOKEN), offset_path=data / "telegram_offset"),
            audit_store=audit, message_store=messages, orchestrator=orchestrator)
        try:
            launch = run.telegram.attach(data / "e2e_state.json")
            run.report["launch"] = launch
            run.report["restarts"]["relaunches"] = launch - 1
            account.ensure_paper_account(runtime.exchange, run.sources, audit, _now)
        except BaseException:
            runtime.close()
            raise
        run.runtime = runtime
        runtime.heartbeat = _Beats(runtime.heartbeat, run)
        start = runtime.start

        def started():
            result = start()
            run.started(result)
            return result

        runtime.start = started
        return runtime

    return build


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--allow-network", action="store_true", help="autoriza GET públicos de solo lectura")
    p.add_argument("--data-dir", required=True, type=Path)
    p.add_argument("--out-dir", required=True, type=Path)
    p.add_argument("--duration", required=True, type=float, help="segundos de este lanzamiento")
    p.add_argument("--interval", type=float, default=30.0)
    p.add_argument("--inject-proposal", action="store_true",
                   help="una propuesta SINTÉTICA por directorio de datos, tras /confirm_startup")
    p.add_argument("--telegram-host", default=LOCAL_HOST, help="solo se admite 127.0.0.1")
    p.add_argument("--telegram-port", type=int, default=0, help="0 = puerto libre")
    return p


def main(argv=None, *, inner_transport=None, on_iteration=None) -> int:
    """`inner_transport`/`on_iteration` solo los inyectan las pruebas."""
    args = _parser().parse_args(argv)
    if not args.allow_network:
        print("RECHAZADO: sin --allow-network no se realiza ninguna petición.", file=sys.stderr)
        return 2
    if args.telegram_host != LOCAL_HOST:
        print("RECHAZADO: el destino de Telegram no es local (solo 127.0.0.1).", file=sys.stderr)
        return 2
    if not (0 < args.interval <= args.duration <= MAX_DURATION_S):
        print("configuración inválida: se exige 0 < interval <= duration <= 26 h", file=sys.stderr)
        return 2
    cap = request_cap(args.duration, args.interval)
    if cap > MAX_GETS:
        print(f"configuración inválida: la corrida pide {cap} GET y el tope por lanzamiento es {MAX_GETS}; "
              "reduce --duration o aumenta --interval", file=sys.stderr)
        return 2
    data, out = args.data_dir.resolve(), args.out_dir.resolve()
    try:
        data.mkdir(exist_ok=True)
        out.mkdir(exist_ok=True)
        telegram = LocalTelegram(out / "telegram_commands.txt", out / "telegram_log.jsonl", args.telegram_port)
    except (OSError, OverflowError) as exc:
        print(f"configuración inválida: {type(exc).__name__}", file=sys.stderr)
        return 2
    inner = inner_transport or (lambda url: _urllib_transport(url, timeout=HTTP_TIMEOUT_S))
    guard = RunGuard(inner, cap)
    sources = PublicMarketSources(BinancePublicClient(transport=guard), clock=_now)
    path = out / f"paper_e2e_{_now().strftime('%Y%m%dT%H%M%S%fZ')}.json"
    run = Run(path, guard, sources, telegram, real_market=inner_transport is None, on_iteration=on_iteration,
              inject=args.inject_proposal, params={"duration_s": args.duration, "interval_s": args.interval, "telegram_url": telegram.url})

    stop = threading.Event()
    reason = ["duration"]

    def on_signal(signum, _frame):
        reason[0] = signal.Signals(signum).name
        threading.Thread(target=stop.set).start()   # set() dentro del manejador podría bloquear wait()

    previous_base, previous_env = T.API_BASE, dict(os.environ)
    handlers = {s: signal.signal(s, on_signal) for s in (signal.SIGINT, signal.SIGTERM)}
    logger = logging.getLogger("swingpilot")
    logger.addHandler(run.errors)
    timer = threading.Timer(args.duration, stop.set)
    timer.daemon = True
    code = 1
    try:
        T.API_BASE = check_local_url(telegram.url)
        for name in [n for n in os.environ if n.lower().endswith("_proxy")]:
            del os.environ[name]                     # un proxy desviaría la petición local (y su token)
        print(f"Telegram local: {telegram.url}; órdenes: {out / 'telegram_commands.txt'}; informe: {path}",
              flush=True)
        run.save()
        timer.start()
        R.supervise(_factory(run, data), stop, interval=args.interval)
        run.report["outcome"], code = f"stopped:{reason[0]}", 0
    except Exception as exc:                         # noqa: BLE001  solo el nombre del tipo
        run.report["outcome"] = f"failed:{type(exc).__name__}"
        print(f"proceso Paper terminado por error ({type(exc).__name__})", file=sys.stderr)
    finally:
        timer.cancel()
        logger.removeHandler(run.errors)
        for signum, handler in handlers.items():
            signal.signal(signum, handler)
        T.API_BASE = previous_base
        os.environ.update(previous_env)
        telegram.close()
        run.report.update(end_utc=_iso(_now()), finished=True)
        with contextlib.suppress(OSError):
            run.save()
    print(f"informe: {path} (resultado={run.report['outcome']}; GET={guard.requests})")
    return code


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    sys.exit(main())
