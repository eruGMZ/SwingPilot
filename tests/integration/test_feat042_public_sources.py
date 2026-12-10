"""FEAT-042 (WP-9a; DEC-055) — pruebas paralelas con fuentes PÚBLICAS REALES. Las pruebas SINTÉTICO no cambian.

Opt-in (omitidas por defecto: la suite normal no hace red):

    RUN_BINANCE_PUBLIC_LIVE=1 .venv/bin/pytest -v -s tests/integration/test_feat042_public_sources.py

Solo lectura, sin credenciales (GuardedTransport + public_only_guard). Sin LLM ni bot real. Ninguna aserción usa un
precio literal: solo relaciones con lo observado.

Clasificación (AC-042-2; decisión del Lead): las CINCO pruebas son SINTÉTICO.

Real en las cinco: precio BTC/USDT, USDT/MXN y filtros públicos, PaperAccountProvider y SimulatedExchange (es Paper),
RiskManager, RiskStateMachine, OperationStore y motores; velas públicas cuando el runtime las pide.
Sustituido o instalado en las cinco: Telegram (servidor HTTP local con el transporte HTTP de producción, token ficticio) y
análisis del Risk Analyst (cuerpo fijo, sin LLM). El reloj es el real salvo en la última prueba.

Por prueba:
- tc_rm_01_flat: SINTÉTICO. Telegram local y análisis fijo instalados pero no ejercidos.
- tc_rm_01_open_position: SINTÉTICO. Telegram local y análisis fijo ejercidos.
- tc_rm_08: SINTÉTICO. Telegram local y análisis fijo ejercidos.
- entry: SINTÉTICO. Telegram local y análisis fijo ejercidos.
- stale_real_data: SINTÉTICO. Reloj desplazado +10 min; datos reales. Telegram local y análisis fijo no ejercidos.

Observación sin sustitución de datos: RecordingSources delega y anota; un espía de paso sobre submit_market anota qué
cotización leyó cada orden.
"""
import contextlib
import json
import os
import socket
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests" / "integration"))

import swingpilot.telegram.transport as T  # noqa: E402
from swingpilot.audit import EventStore  # noqa: E402
from swingpilot.audit.event_store import RiskAuditStore  # noqa: E402
from swingpilot.engines import paper_runner as R  # noqa: E402
from swingpilot.market_data.binance_public import BinancePublicClient, _urllib_transport  # noqa: E402
from swingpilot.market_data.fx_frequency import GuardedTransport  # noqa: E402
from swingpilot.market_data.public_sources import PublicMarketSources  # noqa: E402
from swingpilot.paper.account import PaperAccountProvider, initialize_paper_account  # noqa: E402
from swingpilot.paper.market import read_filters, read_fx, read_price  # noqa: E402
from swingpilot.risk.account import DataUnavailable  # noqa: E402

import test_feat028_cycle as F28  # noqa: E402  (solo el constructor de propuestas y el cuerpo del análisis)

pytestmark = pytest.mark.skipif(os.environ.get("RUN_BINANCE_PUBLIC_LIVE") != "1",
                                reason="opt-in: RUN_BINANCE_PUBLIC_LIVE=1")

OWNER = "owner-42"
ENDPOINTS = ("/api/v3/time", "/api/v3/trades", "/api/v3/exchangeInfo", "/api/v3/klines")
MAX_REQUESTS = 400
TOL = D("0.000001")          # redondeo de los float del veredicto de riesgo; no es una tolerancia de precio
CENT = D("0.01")


def _now():
    return datetime.now(timezone.utc)


class RecordingSources(PublicMarketSources):
    """No sustituye nada: delega en la lectura real y anota lo observado."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.prices, self.fxs = [], []

    def price_btc_usdt(self):
        q = super().price_btc_usdt()
        self.prices.append(q)
        return q

    def fx_usdt_mxn(self):
        q = super().fx_usdt_mxn()
        self.fxs.append(q)
        return q


class LocalTelegram:
    """Servidor HTTP local que imita getUpdates/sendMessage/editMessageReplyMarkup."""

    def __init__(self):
        self.pending, self.sent, self._uid, self._mid = [], [], 0, 0
        fake = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                method = self.path.rsplit("/", 1)[-1]
                if method == "getUpdates":
                    result, fake.pending = fake.pending, []
                elif method == "sendMessage":
                    fake._mid += 1
                    fake.sent.append(body)
                    result = {"message_id": fake._mid}
                else:
                    result = True
                raw = json.dumps({"ok": True, "result": result}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *a):
                pass

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def _push(self, **update):
        self._uid += 1
        self.pending.append(dict(update, update_id=self._uid))

    def message(self, text):
        self._push(message={"from": {"id": OWNER}, "chat": {"id": OWNER}, "text": text, "date": int(time.time())})

    def callback(self, data, ref):
        self._push(callback_query={"from": {"id": OWNER}, "data": data,
                                   "message": {"message_id": ref, "chat": {"id": OWNER}}})

    @property
    def last_message_id(self):
        return str(self._mid)

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


class Live:
    def __init__(self, tmp, telegram):
        self.tg = telegram
        self.guard = GuardedTransport(lambda url: _urllib_transport(url, timeout=10.0), MAX_REQUESTS,
                                      endpoints=ENDPOINTS)
        self.src = RecordingSources(BinancePublicClient(transport=self.guard), clock=_now)
        self.audit = RiskAuditStore(tmp / "audit.db")
        secrets = tmp / "secrets.env"
        secrets.write_text("TELEGRAM_BOT_TOKEN=0:local-fake\n")
        self.rt = R.build_paper_runtime(
            data_dir=tmp / "data", owner_id=OWNER, chat_id=OWNER, clock=_now, sources=self.src,
            transport=T.build_transport_from_file(secrets, offset_path=tmp / "offset"), audit_store=self.audit,
            message_store=EventStore(tmp / "messages.db"), orchestrator=None,
            analysis_lookup=lambda cid, aid=None: {"risk_analysis": F28.RISK_ANALYST_BODY, "synthesis": None})
        event = initialize_paper_account(self.rt.exchange, self.src, self.audit, _now)
        self.initial_usdt = D(str(event["result"]["initial_capital_usdt"]))
        self.rt.states.start_paper(read_fx(self.src, _now).value)
        self.base = self.rt.states.monthly_baseline_mxn()

    def start(self):
        self.rt.start()
        self.tg.message("/confirm_startup")
        self.rt.run_once()
        assert not self.rt.states.safe_mode

    def account(self):
        return PaperAccountProvider(self.rt.exchange, self.src, self.audit, _now).get_account_state()

    def proposal(self):
        """Relativa al precio real observado: stop 1.5 % abajo, zona ±1 %."""
        price = read_price(self.src, _now).value.quantize(CENT)
        stop = (price * D("0.985")).quantize(CENT)
        zone = {"min": float((price * D("0.99")).quantize(CENT)), "max": float((price * D("1.01")).quantize(CENT))}
        p = F28._proposal(entry_price_target=float(price), stop_loss_price=float(stop), entry_zone=zone,
                          timestamp_utc=_now().strftime("%Y-%m-%dT%H:%M:%S.000Z"))
        p["exit_mechanism"] = dict(p["exit_mechanism"], trigger_condition=f"precio <= {stop}")
        return p, price, stop

    def submit(self):
        p, price, stop = self.proposal()
        op = self.rt.service.submit(p)
        assert op["state"] == "RISK_APPROVED", op["record"].get("risk_rejection")
        return op, price, stop

    def equity_event(self, operation_id):
        (ev,) = [e for e in self.audit.by_operation(operation_id) if e["event_type"] == "EQUITY_UPDATE"]
        return ev

    @contextlib.contextmanager
    def spy_orders(self):
        """Paso directo sobre submit_market: anota (orden, cotización BTC/USDT que leyó al ejecutarse)."""
        real_submit, seen = self.rt.exchange.submit_market, []

        def spy(client_order_id, side, quantity):
            n = len(self.src.prices)
            order = real_submit(client_order_id, side, quantity)
            seen.append((order, self.src.prices[n].value))
            return order
        self.rt.exchange.submit_market = spy
        try:
            yield seen
        finally:
            self.rt.exchange.submit_market = real_submit

    def open_position(self):
        """submit → solicitud → /approve → entrada simulada. Devuelve (operation_id, stop, precio leído al enviar)."""
        op, _, stop = self.submit()
        oid = op["operation_id"]
        self.rt.bot.request_authorization(oid)
        ref = self.rt.service.store.get(oid)["record"]["auth_request"]["authorization_reference"]
        with self.spy_orders() as at_send:
            self.tg.callback(f"A:{oid}", ref)
            self.rt.run_once()
        state = self.rt.service.store.get(oid)["state"]
        assert state == "POSITION_OPEN", (state, self.tg.sent[-1]["text"])
        ((order, quote),) = at_send
        return oid, stop, order, quote

    def close_manual(self, oid):
        """/exit + confirmación; afirma el precio de venta (Q59) y espera CLOSED con plazo."""
        self.tg.message(f"/exit {oid}")
        self.rt.run_once()
        self.tg.callback(f"X:{oid}", self.tg.last_message_id)
        with self.spy_orders() as at_send:
            self.rt.run_once()                                    # envía la venta
        ((order, quote),) = at_send
        assert order.side == "SELL"
        (fill,) = self.rt.exchange.fills(order.client_order_id)
        assert fill.price == quote * (1 - self.rt.exchange.config.slippage_rate) < quote
        # El Fiscal Ledger exige la vela USDTMXN de 1 min de la venta ya CERRADA: hasta entonces EXIT_PENDING.
        closes = fill.executed_utc.replace(second=0, microsecond=0) + timedelta(minutes=1, seconds=1)
        time.sleep(max(0.0, (closes - _now()).total_seconds()))
        deadline = time.monotonic() + 15
        while self.rt.service.store.get(oid)["state"] != "CLOSED" and time.monotonic() < deadline:
            self.rt.run_once()
            if self.rt.service.store.get(oid)["state"] != "CLOSED":
                time.sleep(1)
        return self.rt.service.store.get(oid)["state"]

    def dd(self):
        """Fórmula del contrato con las cotizaciones que `update_equity` acaba de leer."""
        got = self.rt.exits.update_equity()
        b = self.rt.exchange.balances()
        equity_mxn = (b.usdt_free + b.btc_total * self.src.prices[-1].value) * self.src.fxs[-1].value
        assert got == (self.base - equity_mxn) / self.base * 100
        return got

    def close(self):
        print(f"\n[red] GET públicos: {self.guard.requests}; último precio BTC/USDT "
              f"{self.src.prices[-1].value if self.src.prices else None}; último USDT/MXN "
              f"{self.src.fxs[-1].value if self.src.fxs else None}")
        self.rt.close()


@pytest.fixture
def live(tmp_path, monkeypatch):
    for name in ("TELEGRAM_BOT_TOKEN", "BINANCE_API_KEY", "BINANCE_API_SECRET", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    tg = LocalTelegram()
    monkeypatch.setattr(T, "API_BASE", tg.url)
    assert T.API_BASE.startswith("http://127.0.0.1:"), "Telegram debe apuntar al servidor local"
    with R.public_only_guard(), monkeypatch.context() as dns:    # se deshace antes de salir de la guarda
        resolve = socket.getaddrinfo

        def no_telegram(host, *args, **kwargs):
            name = host.decode() if isinstance(host, bytes) else str(host)
            if "telegram" in name.lower():
                raise PermissionError(f"la prueba no accede a Telegram real: {name}")
            return resolve(host, *args, **kwargs)

        dns.setattr(socket, "getaddrinfo", no_telegram)
        env = None
        try:
            env = Live(tmp_path, tg)
            yield env
        finally:
            if env is not None:
                env.close()
            tg.close()


def test_tc_rm_01_flat_equity_from_real_price_and_fx(live):
    """Sin posición ni Telegram: equity = efectivo del libro; en MXN usa el USDT/MXN real leído en la evaluación.
    El runtime sin confirmar queda en SAFE_MODE: la propuesta se rechaza (verificación 11), pero el equity ya se
    calculó y auditó en la verificación 2."""
    p, _, _ = live.proposal()
    op = live.rt.service.submit(p)
    assert op["state"] == "RISK_REJECTED" and op["record"]["risk_rejection"]["active_locks"] == ["SAFE_MODE"]
    cash = live.rt.exchange.balances().usdt_free
    assert cash == live.initial_usdt > 0
    event = live.equity_event(op["operation_id"])
    inputs, result = event["inputs"], event["result"]
    assert D(str(inputs["price_btc_usdt"])) == live.src.prices[-1].value     # precio real guardado
    assert D(str(inputs["fx_usdt_mxn"])) == live.src.fxs[-1].value
    assert D(str(inputs["btc_total"])) == 0                                  # sin posición: no pondera
    assert abs(D(str(result["equity_usdt"])) - cash) < TOL
    assert abs(D(str(result["market_value_usdt"]))) == 0
    assert abs(D(str(result["equity_mxn"])) - cash * live.src.fxs[-1].value) < TOL
    assert not live.tg.sent


def test_tc_rm_01_open_position_equity_follows_balances_and_real_price(live):
    live.start()
    oid, _, order, _ = live.open_position()
    b = live.rt.exchange.balances()
    assert b.btc_total == order.filled_quantity > 0 and b.usdt_free < live.initial_usdt
    s = live.account()
    assert (s.cash_usdt, s.btc_total) == (b.usdt_free, b.btc_total)
    assert (s.price_btc_usdt, s.fx_usdt_mxn) == (live.src.prices[-1].value, live.src.fxs[-1].value)
    live.dd()                                                    # equity a mercado == fórmula
    assert live.close_manual(oid) == "CLOSED"
    again, _, _ = live.submit()
    eq = D(str(again["record"]["risk_approval"]["risk_calculations"]["equity_at_evaluation"]))
    assert abs(eq - live.rt.exchange.balances().usdt_free) < TOL  # sin posición: solo efectivo


def test_tc_rm_08_drawdown_calculation_unrealized_and_realized(live):
    """Solo el CÁLCULO. No fuerza ni afirma el bloqueo del 5 %."""
    assert live.base == D("3000")                                 # referencia contractual, no es un precio
    live.start()
    oid, _, order, _ = live.open_position()
    (buy,) = live.rt.exchange.fills(order.client_order_id)
    live.dd()                                                     # no realizada
    b, price = live.rt.exchange.balances(), live.src.prices[-1].value
    unrealized = b.usdt_free + b.btc_total * price - live.initial_usdt
    assert abs(unrealized - (buy.quantity * (price - buy.price) - buy.fee_usdt)) < TOL
    assert live.close_manual(oid) == "CLOSED"
    assert live.rt.exchange.balances().btc_total == 0
    fills = live.rt.exchange.fills()
    realized = sum((f.quantity * f.price * (1 if f.side == "SELL" else -1) - f.fee_usdt) for f in fills)
    assert {f.side for f in fills} == {"BUY", "SELL"}
    assert abs((live.rt.exchange.balances().usdt_free - live.initial_usdt) - realized) < TOL
    live.dd()                                                     # realizada


def test_entry_relative_to_observed_price_with_slippage_and_stop(live):
    live.start()
    f = read_filters(live.src, _now)
    oid, stop, order, quote = live.open_position()
    op = live.rt.service.store.get(oid)
    proposal, ha = op["record"]["proposal"], op["record"]["human_authorization"]
    # aprobación por el backend, relativa a la propuesta
    assert ha["authorized_by"] == "OWNER" and op["record"]["authorized_owner_id"] == OWNER
    assert D(ha["price_limits"]["entry_max"]) == D(str(proposal["entry_price_target"]))
    assert D(ha["price_limits"]["stop_loss_min"]) == D(str(proposal["stop_loss_price"])) == stop
    # cantidad dentro de lo autorizado y de los filtros reales
    qty = order.filled_quantity
    assert 0 < qty <= D(ha["max_quantity"]) and qty % f.step_size == 0 and qty >= f.min_qty
    assert qty * quote >= f.min_notional
    # Q59: MARKET al precio público con slippage adverso
    slip = live.rt.exchange.config.slippage_rate
    assert slip == D("0.001")
    (fill,) = live.rt.exchange.fills(order.client_order_id)
    assert fill.price == quote * (1 + slip) > quote
    # stop colocado (no se afirma su disparo)
    (placed,) = [o for o in live.rt.exchange.open_orders() if o.order_type == "STOP_LOSS"]
    assert placed.level_price == stop < fill.price and placed.quantity == qty
    assert live.rt.exchange.balances().btc_locked == qty
    assert any(m["chat_id"] == OWNER and m.get("reply_markup") for m in live.tg.sent)   # solicitud con botones


def test_stale_real_data_blocks_without_default(live):
    """Datos reales leídos 'tarde' (reloj +10 min): ni la lectura ni la cuenta entregan valor."""
    late = lambda: _now() + timedelta(minutes=10)  # noqa: E731
    with pytest.raises(DataUnavailable):
        read_price(live.src, late)
    with pytest.raises(DataUnavailable):
        read_fx(live.src, late)
    with pytest.raises(DataUnavailable):
        PaperAccountProvider(live.rt.exchange, live.src, live.audit, late).get_account_state()
