"""Corrida de humo de Paper con fuentes públicas reales (FEAT-041; DEC-055). SOLO LECTURA.

Lee precio, USDT/MXN y filtros con `PublicMarketSources` (los lectores del runtime de Paper), les
aplica las comprobaciones de `paper.market` y valora una cuenta de Paper nueva en un directorio
temporal dentro de `out_dir` (se borra al terminar). NO envía ninguna orden (ni simulada), no usa
credenciales, Telegram ni LLM. Todo fallo
queda registrado como fallo; nunca se inventa un valor. No abre red: el transporte real lo
construye solo `scripts/paper_smoke.py` tras `--allow-network`.
"""
from __future__ import annotations

import json
import tempfile
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Callable

from swingpilot.audit.event_store import RiskAuditStore
from swingpilot.paper.account import PaperAccountProvider, initialize_paper_account
from swingpilot.paper.exchange import SimulatedExchange
from swingpilot.paper.market import MAX_AGE, read_filters, read_fx, read_price
from swingpilot.risk.manager import RiskConfig

from .binance_public import DEFAULT_BASE_URL
from .candles import SYMBOL
from .fx_frequency import GuardedTransport
from .public_sources import FX_SYMBOL

TOOL_VERSION = "1.0.0"
REPORT_SCHEMA = "swingpilot.paper_smoke_report/1"
ENDPOINTS = ("/api/v3/time", "/api/v3/trades", "/api/v3/exchangeInfo")  # solo GET
EXPECTED_GETS = 12  # sin reintentos: lecturas sueltas 5 + cuenta de Paper 7
DEFAULT_MAX_REQUESTS, HARD_MAX_REQUESTS = 24, 50  # 24 = cada GET con su único reintento
HTTP_TIMEOUT_S = 10.0
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _iso(ts: datetime) -> str:
    return ts.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _error(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"[:300]


class _Fixed:
    """Entrega a `paper.market.read_*` el dato ya leído, para fecharlo contra un `ahora` posterior."""

    def __init__(self, value):
        self._value = value

    def price_btc_usdt(self):
        return self._value

    fx_usdt_mxn = instrument_filters = price_btc_usdt


def run_smoke(sources, *, guard: GuardedTransport, clock: Callable[[], datetime], out_dir: Path,
              base_url: str = DEFAULT_BASE_URL) -> dict:
    start = clock()
    cfg = RiskConfig()
    checks: list[dict] = []
    read: dict[str, dict] = {}

    def check(name: str, passed: bool, detail: str = "") -> None:
        checks.append({"name": name, "passed": bool(passed), "detail": detail})

    def quote(key: str, symbol: str, getter, reader, limit: timedelta) -> None:
        rec: dict = {"symbol": symbol, "limit_s": limit.total_seconds()}
        read[key] = rec
        try:
            q = getter()
            rows = guard.last.get("/api/v3/trades")
            rec["source_trade_time_utc"] = _iso(_EPOCH + timedelta(milliseconds=rows[0]["time"]))
            now = clock()
            rec.update(value=str(q.value), quote_timestamp_utc=_iso(q.timestamp_utc), checked_utc=_iso(now),
                       age_s=(now - q.timestamp_utc).total_seconds())
            reader(_Fixed(q), now)
            if now - q.timestamp_utc > limit:
                raise ValueError(f"antigüedad mayor que el límite de {limit.total_seconds():.0f} s")
        except Exception as exc:
            rec["error"] = _error(exc)
            check(f"{key}_read_and_fresh", False, rec["error"])
        else:
            check(f"{key}_read_and_fresh", True)

    quote("price", SYMBOL, sources.price_btc_usdt, read_price, MAX_AGE)
    quote("fx", FX_SYMBOL, sources.fx_usdt_mxn, read_fx, min(MAX_AGE, cfg.fx_max_age))

    rec = {"symbol": SYMBOL, "limit_s": MAX_AGE.total_seconds(),
           "timestamp_basis": "hora local de la petición (exchangeInfo no fecha los filtros)"}
    read["filters"] = rec
    try:
        f = sources.instrument_filters()
        now = clock()
        read_filters(_Fixed(f), now)
        rec.update(step_size=str(f.step_size), min_qty=str(f.min_qty), min_notional=str(f.min_notional),
                   timestamp_utc=_iso(f.timestamp_utc), checked_utc=_iso(now),
                   age_s=(now - f.timestamp_utc).total_seconds())
    except Exception as exc:
        rec["error"] = _error(exc)
        check("filters_read_and_valid", False, rec["error"])
    else:
        check("filters_read_and_valid", True)

    account = _account(sources, clock, check, Path(out_dir))
    end = clock()
    return {
        "schema": REPORT_SCHEMA, "tool_version": TOOL_VERSION,
        "run": {"start_utc": _iso(start), "end_utc": _iso(end),
                "stop_reason": "rate_limited" if guard.limited_code is not None
                else "request_cap" if guard.cap_hit else "completed"},
        "source": {"base_url": base_url, "endpoints": list(guard.endpoints), "method": "GET", "auth": "none"},
        "requests": {"made": guard.requests, "cap": guard.max_requests, "expected": EXPECTED_GETS},
        "sources": read, "account": account, "checks": checks,
        "orders": "ninguna: una orden (aun simulada) queda fuera de esta corrida",
        "result": "passed" if all(c["passed"] for c in checks) else "failed",
    }


def _account(sources, clock, check, out_dir: Path) -> dict:
    """Cuenta de Paper nueva en un directorio temporal, por el mismo código del runtime."""
    out: dict = {}
    exchange = audit = None
    step = "account_initialization"
    try:
        out_dir.mkdir(parents=False, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="swingpilot-smoke-", dir=out_dir) as tmp:
            try:
                audit = RiskAuditStore(Path(tmp) / "audit.db")
                exchange = SimulatedExchange(Path(tmp) / "paper_exchange.db", market=sources,
                                             run_mode="PAPER", clock=clock)
                event = initialize_paper_account(exchange, sources, audit, clock)
                initial = Decimal(str(event["result"]["initial_capital_usdt"]))
                out["initial_capital_usdt"] = str(initial)
                out["initial_fx_usdt_mxn"] = str(event["inputs"]["fx_usdt_mxn"])
                check(step, True)
                step = "account_valuation"
                s = PaperAccountProvider(exchange, sources, audit, clock).get_account_state()
                if s.cash_usdt != initial or s.btc_total != 0:
                    raise ValueError("los saldos de la cuenta nueva no coinciden con el capital inicial")
                equity = s.cash_usdt + s.btc_total * s.price_btc_usdt
                out.update(cash_usdt=str(s.cash_usdt), btc_total=str(s.btc_total),
                           price_btc_usdt=str(s.price_btc_usdt), fx_usdt_mxn=str(s.fx_usdt_mxn),
                           equity_usdt=str(equity), equity_mxn=str(equity * s.fx_usdt_mxn))
                check(step, True)
            finally:
                for opened in (exchange, audit):
                    if opened is not None:
                        opened.close()
    except Exception as exc:
        out["error"] = _error(exc)
        check(step, False, out["error"])
        if step == "account_initialization":
            check("account_valuation", False, "no intentada: la inicialización falló")
    return out


def write_report(report: dict, out_dir: Path) -> Path:
    """Escribe solo `paper_smoke_<inicio>.json` dentro de `out_dir`; nunca sobrescribe."""
    stamp = report["run"]["start_utc"].replace("-", "").replace(":", "").replace(".", "")
    path = Path(out_dir) / f"paper_smoke_{stamp}.json"
    data = json.dumps(report, indent=2, allow_nan=False, sort_keys=True)
    with open(path, "x", encoding="utf-8") as fh:
        fh.write(data + "\n")
    return path
