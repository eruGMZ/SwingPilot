"""FEAT-030: fuentes públicas (AC-030-1..4). Sin red: transporte sintético."""
import io
import json
import sys
import urllib.error
import urllib.parse
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from local_http import REDIRECT_CODES, no_proxy_env, redirect_to, serve  # noqa: F401
from swingpilot.market_data import BinancePublicClient, SyntheticTransport
from swingpilot.market_data import binance_public as BP
from swingpilot.market_data.public_sources import EarlyCloseCandle, PublicMarketSources
from swingpilot.paper.exchange import SimulatedExchange
from swingpilot.paper.market import read_filters, read_fx, read_price
from swingpilot.risk.account import DataUnavailable

NOW = datetime(2026, 12, 8, 12, 0, 30, tzinfo=timezone.utc)
MIN = 60_000


def ms(ts):
    return int(ts.timestamp() * 1000)


LAST_CLOSED = ms(NOW.replace(second=0)) - MIN
LOT = {"filterType": "LOT_SIZE", "stepSize": "0.00001000", "minQty": "0.00001000"}
NOTIONAL = {"filterType": "NOTIONAL", "minNotional": "5.00000000"}


def row(t, o="100.1", h="101", l="99", c="100.2"):
    return [t, o, h, l, c, "1", t + MIN - 1]


class Fake:
    def __init__(self):
        self.urls, self.errors, self.gap = [], [], set()
        self.server = ms(NOW)
        self.trades = {"BTCUSDT": [{"price": "100000.10", "time": ms(NOW) - 1000}],
                       "USDTMXN": [{"price": "18.1234", "time": ms(NOW) - 2000}]}
        self.info = {"symbols": [{"symbol": "BTCUSDT", "filters": [LOT, NOTIONAL]}]}
        self.klines = None

    def __call__(self, url):
        self.urls.append(url)
        if self.errors:
            err = self.errors.pop(0)
            if err is not None:
                raise err
        u = urllib.parse.urlparse(url)
        q = dict(urllib.parse.parse_qsl(u.query))
        if u.path == "/api/v3/time":
            return {"serverTime": self.server}
        if u.path == "/api/v3/trades":
            return self.trades[q["symbol"]]
        if u.path == "/api/v3/exchangeInfo":
            return self.info
        assert u.path == "/api/v3/klines" and q["symbol"] == "BTCUSDT" and q["interval"] == "1m"
        if self.klines is not None:
            return self.klines
        out, t = [], int(q["startTime"])
        while t <= int(q["endTime"]) and len(out) < int(q["limit"]):
            if t not in self.gap:
                out.append(row(t))
            t += MIN
        return out


def sources(fake, now=NOW):
    pauses = []
    s = PublicMarketSources(BinancePublicClient(transport=SyntheticTransport(fake)),
                            clock=lambda: now, sleep=pauses.append)
    s.pauses = pauses
    return s


def since(minutes):
    return NOW.replace(second=0) - timedelta(minutes=minutes)


# AC-030-1
def test_candles_closed_ascending_decimal_and_paginated():
    fake = Fake()
    out = sources(fake).closed_candles(since(2500))
    opens = [ms(c.open_utc) for c in out]
    assert opens == list(range(ms(since(2500)), LAST_CLOSED + 1, MIN))  # sin la vela en formación
    assert len([u for u in fake.urls if "klines" in u]) == 3
    assert out[0].open == D("100.1")


def test_old_gaps_pass_and_are_not_filled():
    fake = Fake()
    fake.gap = {LAST_CLOSED - 8 * MIN, LAST_CLOSED - 7 * MIN}
    opens = [ms(c.open_utc) for c in sources(fake).closed_candles(since(10))]
    assert opens == [t for t in range(ms(since(10)), LAST_CLOSED + 1, MIN) if t not in fake.gap]


@pytest.mark.parametrize("missing", [1, 4])  # minutos antes de la última cerrada
def test_nothing_after_a_recent_hole(missing):
    fake = Fake()
    hole = LAST_CLOSED - missing * MIN
    fake.gap = {hole}
    s = sources(fake)
    assert [ms(c.open_utc) for c in s.closed_candles(since(10))] == list(
        range(ms(since(10)), hole, MIN))
    fake.gap = set()  # publicada tarde: se recupera desde la última entregada
    assert hole in [ms(c.open_utc) for c in s.closed_candles(since(missing + 2))]


def test_recent_hole_at_the_start_delivers_nothing():
    fake = Fake()
    fake.gap = {ms(since(3))}
    assert sources(fake).closed_candles(since(3)) == []


@pytest.mark.parametrize("ahead", [timedelta(seconds=1), timedelta(days=1)])
def test_since_in_the_future(ahead):
    with pytest.raises(DataUnavailable, match="futuro"):
        sources(Fake()).closed_candles(NOW + ahead)


def test_early_close_candle_is_a_distinct_error():
    fake = Fake()
    bad = row(LAST_CLOSED)
    bad[6] -= 30_000
    fake.klines = [bad]
    with pytest.raises(EarlyCloseCandle) as info:
        sources(fake).closed_candles(since(1))
    assert isinstance(info.value, DataUnavailable) and ms(info.value.open_utc) == LAST_CLOSED


def test_since_mid_minute_includes_that_candle():
    out = sources(Fake()).closed_candles(since(3) + timedelta(seconds=40))
    assert out[0].open_utc == since(3)


@pytest.mark.parametrize("server_skew,local_skew", [(0, 120), (120, 0)])
def test_closed_by_the_earlier_of_server_and_local_clock(server_skew, local_skew):
    fake = Fake()
    fake.server += server_skew * 1000
    out = sources(fake, NOW + timedelta(seconds=local_skew)).closed_candles(since(3))
    assert ms(out[-1].open_utc) == LAST_CLOSED


def test_recovery_after_downtime_is_accepted_by_the_exchange(tmp_path):
    s = sources(Fake())
    ex = SimulatedExchange(tmp_path / "paper.db", market=s, run_mode=None, clock=lambda: NOW)
    candles = s.closed_candles(since(1500))
    for c in candles:
        ex.process_candle(c)
    mark = ex._db.execute("SELECT candle_open_utc FROM watermark").fetchone()[0]
    assert len(candles) == 1500 and datetime.fromisoformat(mark) == candles[-1].open_utc


@pytest.mark.parametrize("klines", [
    {"code": -1}, [row(LAST_CLOSED), row(LAST_CLOSED - MIN)], [row(LAST_CLOSED)] * 2,
    [row(LAST_CLOSED + MIN)], [row(LAST_CLOSED - 100 * MIN)], [row(LAST_CLOSED + 1)],
    [row(LAST_CLOSED, o=100.1)], [row(LAST_CLOSED, h="NaN")], [row(LAST_CLOSED, l="0")],
    [row(LAST_CLOSED, h="50")], [[LAST_CLOSED, "1"]],
])
def test_bad_candles_fail_closed(klines):
    fake = Fake()
    fake.klines = klines
    with pytest.raises(DataUnavailable):
        sources(fake).closed_candles(since(5))


def test_failed_later_page_delivers_nothing():
    fake = Fake()
    fake.errors = [None, None, http(400)]
    with pytest.raises(DataUnavailable):
        sources(fake).closed_candles(since(1500))


@pytest.mark.parametrize("bad", [None, "1", 0, 1.5])
def test_bad_server_time_and_naive_since(bad):
    fake = Fake()
    fake.server = bad
    with pytest.raises(DataUnavailable):
        sources(fake).closed_candles(since(5))
    with pytest.raises(DataUnavailable):
        sources(Fake()).closed_candles(datetime(2026, 12, 8))


# AC-030-2
def test_quotes_and_filters():
    s = sources(Fake())
    assert read_price(s, NOW).value == D("100000.10")
    fx = read_fx(s, NOW)
    assert fx.value == D("18.1234") and fx.timestamp_utc == NOW - timedelta(seconds=2)
    f = read_filters(s, NOW)
    assert (f.step_size, f.min_qty, f.min_notional, f.timestamp_utc) == (
        D("0.00001"), D("0.00001"), D("5"), NOW)


def test_quote_is_never_stamped_after_the_request():
    fake = Fake()
    fake.trades["BTCUSDT"][0]["time"] = ms(NOW) + 1000  # dentro de la tolerancia
    assert sources(fake).price_btc_usdt().timestamp_utc == NOW


def test_trade_beyond_server_time_tolerance():
    fake = Fake()
    fake.trades["BTCUSDT"][0]["time"] = ms(NOW) + 1001
    with pytest.raises(DataUnavailable, match="posterior"):
        sources(fake).price_btc_usdt()


@pytest.mark.parametrize("skew", [timedelta(minutes=10), -timedelta(minutes=10)])
def test_quote_age_ignores_local_clock_skew(skew):
    """skew = servidor menos local."""
    fake = Fake()
    fake.server = ms(NOW + skew)
    fake.trades["USDTMXN"][0]["time"] = fake.server - 2000
    assert read_fx(sources(fake), NOW).timestamp_utc == NOW - timedelta(seconds=2)
    fake.trades["USDTMXN"][0]["time"] = fake.server - 301_000
    with pytest.raises(DataUnavailable, match="vencido"):
        read_fx(sources(fake), NOW)


@pytest.mark.parametrize("server", [None, "1", 0, urllib.error.URLError("x")])
def test_quote_needs_server_time(server):
    fake = Fake()
    if isinstance(server, Exception):
        fake.errors = [None, server, server]
    else:
        fake.server = server
    with pytest.raises(DataUnavailable):
        sources(fake).price_btc_usdt()


def test_old_last_trade_is_stale():
    fake = Fake()
    fake.trades["USDTMXN"][0]["time"] = ms(NOW - timedelta(minutes=5, seconds=1))
    with pytest.raises(DataUnavailable, match="vencido"):
        read_fx(sources(fake), NOW)


def test_no_cache():
    fake = Fake()
    s = sources(fake)
    s.fx_usdt_mxn()
    fake.trades["USDTMXN"] = []
    with pytest.raises(DataUnavailable):
        s.fx_usdt_mxn()


def test_strictest_notional_wins_and_min_notional_alone_is_enough():
    fake = Fake()
    mn = {"filterType": "MIN_NOTIONAL", "minNotional": "10"}
    fake.info["symbols"][0]["filters"] = [LOT, NOTIONAL, mn]
    assert sources(fake).instrument_filters().min_notional == D("10")
    fake.info["symbols"][0]["filters"] = [LOT, mn]
    assert sources(fake).instrument_filters().min_notional == D("10")


# AC-030-3
@pytest.mark.parametrize("payload", [
    [], {}, None, [{}], [{"price": 18.1, "time": 1}], [{"price": "NaN", "time": 1}],
    [{"price": "Infinity", "time": 1}], [{"price": "-1", "time": 1}], [{"price": "x", "time": 1}],
    [{"price": "18"}], [{"price": "18", "time": "1"}], [{"price": "18", "time": 10 ** 30}],
])
def test_bad_quote_payload(payload):
    fake = Fake()
    fake.trades["USDTMXN"] = payload
    with pytest.raises(DataUnavailable):
        sources(fake).fx_usdt_mxn()


@pytest.mark.parametrize("symbol,filters", [
    ("ETHUSDT", [LOT, NOTIONAL]), ("BTCUSDT", [NOTIONAL]), ("BTCUSDT", [LOT]),
    ("BTCUSDT", [LOT, LOT, NOTIONAL]), ("BTCUSDT", [{**LOT, "stepSize": "0"}, NOTIONAL]),
    ("BTCUSDT", [LOT, {"filterType": "NOTIONAL"}]),
])
def test_bad_filters(symbol, filters):
    fake = Fake()
    fake.info = {"symbols": [{"symbol": symbol, "filters": filters}]}
    with pytest.raises(DataUnavailable):
        sources(fake).instrument_filters()


def http(code):
    return urllib.error.HTTPError("u", code, "e", {}, io.BytesIO())


@pytest.mark.parametrize("error", [http(503), urllib.error.URLError("x"), TimeoutError(),
                                   ConnectionResetError()])
def test_one_retry_on_transient_error(error):
    fake = Fake()
    fake.errors = [error]
    s = sources(fake)
    assert s.price_btc_usdt().value > 0
    assert len(fake.urls) == 3 and len(s.pauses) == 1


@pytest.mark.parametrize("errors,calls", [
    ([http(503), http(503), http(503)], 2), ([http(400)], 1), ([http(418)], 1), ([http(429)], 1),
    ([json.JSONDecodeError("x", "", 0)], 1),
])
@pytest.mark.parametrize("read", ["price_btc_usdt", "instrument_filters"])
def test_never_more_than_one_retry(errors, calls, read):
    fake = Fake()
    fake.errors = list(errors)
    with pytest.raises(DataUnavailable):
        getattr(sources(fake), read)()
    assert len(fake.urls) == calls


# AC-030-4
def test_only_public_paths_symbols_and_no_credentials():
    fake = Fake()
    s = sources(fake)
    s.price_btc_usdt(), s.fx_usdt_mxn(), s.instrument_filters(), s.closed_candles(since(2))
    for url in fake.urls:
        u = urllib.parse.urlparse(url)
        q = dict(urllib.parse.parse_qsl(u.query))
        assert u.netloc == "data-api.binance.vision" and u.path in BP._ALLOWED_PATHS
        assert q.get("symbol", "BTCUSDT") in ("BTCUSDT", "USDTMXN")
        assert not {"signature", "timestamp", "apiKey"} & set(q)
    assert set(BP._ALLOWED_PATHS) == {"/api/v3/klines", "/api/v3/time", "/api/v3/trades",
                                      "/api/v3/exchangeInfo"}
    src = (Path(BP.__file__).parent / "public_sources.py").read_text().lower()
    for banned in ("apikey", "api_key", "x-mbx", "signature", "hmac", "secret", "environ",
                   "getenv", "/account", "/order", "/sapi", "urlopen", "urllib.request", "open_no_redirect",
                   "build_opener"):
        assert banned not in src


# FEAT-031: tipo de cambio a la hora de la operación
OP_TIME = NOW - timedelta(minutes=2, seconds=10)  # 11:58:20
OP_MINUTE = ms(OP_TIME.replace(second=0))


def fx_page(zero=0, missing=(), close="18.5"):
    """Velas USDTMXN hasta la de la operación; las `zero` más recientes sin operaciones."""
    return [[t, "18", "19", "17", close if i == zero else "18", "1", t + MIN - 1, "0",
             0 if i < zero else 3]
            for i in range(4, -1, -1) if (t := OP_MINUTE - i * MIN) not in missing]


class FxFake(Fake):
    def __call__(self, url):
        if "/klines" in url:
            self.urls.append(url)
            assert "symbol=USDTMXN" in url and f"endTime={OP_MINUTE}" in url
            return self.klines
        return super().__call__(url)


def fx_at(page, when=OP_TIME, now=NOW):
    fake = FxFake()
    fake.klines = page
    return sources(fake, now).fx_usdt_mxn_at(when)


@pytest.mark.parametrize("zero", [0, 1, 4])
def test_fx_at_uses_latest_candle_with_trades(zero):
    q = fx_at(fx_page(zero))
    assert (q.value, ms(q.timestamp_utc)) == (D("18.5"), OP_MINUTE - zero * MIN)


@pytest.mark.parametrize("page", [
    [], fx_page(5), fx_page(missing={OP_MINUTE}), fx_page(1, missing={OP_MINUTE - MIN}),
    [r[:6] + [r[0] + 1000] + r[7:] for r in fx_page()],
    [r[:8] for r in fx_page()], fx_page(close="0"),
])
def test_fx_at_fails_closed(page):
    with pytest.raises(DataUnavailable):
        fx_at(page)


def test_fx_at_requires_the_operation_candle_closed():
    closes = OP_TIME.replace(second=0) + timedelta(minutes=1)
    with pytest.raises(DataUnavailable, match="no ha cerrado"):
        fx_at(fx_page(), now=closes - timedelta(milliseconds=1))
    assert fx_at(fx_page(), now=closes).value == D("18.5")
    with pytest.raises(DataUnavailable, match="zona horaria"):
        fx_at(fx_page(), when=OP_TIME.replace(tzinfo=None))


# ------------------------------------------------------------- FEAT-043: ninguna redirección se sigue
def _client_to(origin) -> BinancePublicClient:
    """Cliente con el transporte real; solo se reescribe el destino al servidor local (el cliente exige https)."""
    return BinancePublicClient(transport=lambda url: BP._urllib_transport(
        origin.url + url.removeprefix(BP.DEFAULT_BASE_URL), timeout=0.5))


@pytest.mark.parametrize("code", REDIRECT_CODES)
def test_ac_043_1_redirect_is_rejected_without_following(code):
    with serve((200, {}, b'{"serverTime": 1}')) as target, serve(redirect_to(code, target.url + "/x")) as origin:
        with pytest.raises(BP.PublicApiError) as e:
            _client_to(origin).server_time_ms()
    assert len(origin.requests) == 1 and target.requests == []
    assert isinstance(e.value.__cause__, urllib.error.HTTPError) and e.value.__cause__.code == code


def test_ac_043_4_success_unchanged():
    with serve((200, {}, b'{"serverTime": 42}')) as origin:
        assert _client_to(origin).server_time_ms() == 42


@pytest.mark.parametrize("code", [404, 503])
def test_ac_043_4_error_statuses_unchanged(code):
    with serve((code, {}, b"{}")) as origin:
        with pytest.raises(BP.PublicApiError) as e:
            _client_to(origin).server_time_ms()
    assert e.value.__cause__.code == code


def test_ac_043_4_timeout_unchanged():
    with serve((200, {}, b"{}"), delay=1.5) as origin:
        with pytest.raises(BP.PublicApiError) as e:
            _client_to(origin).server_time_ms()
    assert isinstance(e.value.__cause__, TimeoutError)
