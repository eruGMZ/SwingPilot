"""FEAT-031: Fiscal Ledger (AC-031-1..4; TC-FL-001..005). Sin red."""
import ast
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src"
sys.path.insert(0, str(SRC))

from swingpilot.execution.exchange import Fill, Order
from swingpilot.fiscal import FiscalLedger, LedgerError, UnsupportedFills
from swingpilot.fiscal.ledger import operation_time
from swingpilot.paper.market import Quote
from swingpilot.risk.account import DataUnavailable

NOW = datetime(2026, 12, 8, 18, 0, 30, tzinfo=timezone.utc)


def minute(ts):
    return ts.replace(second=0, microsecond=0)


def execution(cid, side, qty, price, *, at=NOW, candle=None, fee="0.5", placed=None):
    fee = D(fee) if isinstance(fee, str) else fee
    order = Order(cid, side, "MARKET", D(qty), D(qty), None, "FILLED", None, placed or at)
    return order, [Fill(1, cid, side, D(qty), D(price), fee, at, candle)]


def record(ledger, cid, side, qty, price, *, tc="18", at=NOW, recorded=None, **kw):
    order, fills = execution(cid, side, qty, price, at=at, **kw)
    when = operation_time(order, fills[0])
    return ledger.record_fill(order, fills, Quote(D(tc), minute(when)),
                              now=recorded or when + timedelta(minutes=2))


@pytest.fixture
def paper(tmp_path):
    return FiscalLedger(tmp_path / "paper_trades.db", kind="PAPER")


@pytest.fixture(params=["PAPER", "REAL"])
def either(request, tmp_path):
    name = "trades.db" if request.param == "REAL" else "paper_trades.db"
    ledger = FiscalLedger(tmp_path / name, kind=request.param)
    ledger.exchange = "PAPER" if request.param == "PAPER" else "Binance"
    return ledger


def raw(ledger, order_id, accion="BUY", cantidad="0.01", cost=None, verb="INSERT"):
    ledger._db.execute(
        f"{verb} INTO trades(fecha_utc, fecha_mxn, activo, accion, cantidad, precio_usdt, "
        "monto_usdt, tc_mxn_usd, monto_mxn, costo_acum_mxn, exchange, order_id) VALUES "
        "('2026-12-08T18:00:00+00:00','2026-12-08','BTC/USDT',?,?,1,1,1,1,?,?,?)",
        (accion, cantidad, cost, ledger.exchange, order_id))


# TC-FL-001
def test_ddl(either):
    info = either._db.execute("PRAGMA table_info(trades)").fetchall()
    assert [(r[1], r[2], r[3], r[4]) for r in info] == [
        ("id", "INTEGER", 0, None), ("fecha_utc", "TIMESTAMP", 1, None),
        ("fecha_mxn", "DATE", 1, None), ("activo", "VARCHAR(10)", 1, None),
        ("accion", "VARCHAR(4)", 1, None), ("cantidad", "DECIMAL(18,8)", 1, None),
        ("precio_usdt", "DECIMAL(18,6)", 1, None), ("monto_usdt", "DECIMAL(18,4)", 1, None),
        ("tc_mxn_usd", "DECIMAL(10,6)", 1, None), ("monto_mxn", "DECIMAL(18,4)", 1, None),
        ("comisiones_mxn", "DECIMAL(10,4)", 0, "0"), ("costo_acum_mxn", "DECIMAL(18,4)", 0, None),
        ("ganancia_mxn", "DECIMAL(18,4)", 0, None), ("metodo_costo", "VARCHAR(10)", 0, "'FIFO'"),
        ("exchange", "VARCHAR(20)", 0, "'Binance'"), ("order_id", "VARCHAR(64)", 1, None)]
    names = dict(either._db.execute("SELECT name, type FROM sqlite_master"))
    assert {n for n in names if n.startswith("trades_") and names[n] == "index"} == {
        "trades_fecha_mxn", "trades_activo", "trades_accion"}
    assert names["resumen_anual"] == names["posicion_abierta"] == "view"


# TC-FL-002, TC-FL-003
def test_constraints_and_immutability(either):
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        raw(either, "x", accion="HOLD")
    raw(either, "a")
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):  # TC-FL-003
        raw(either, "a")
    for sql in ("UPDATE trades SET cantidad=2", "DELETE FROM trades",
                "UPDATE ledger_meta SET value='x'", "DELETE FROM ledger_meta"):
        with pytest.raises(sqlite3.IntegrityError, match="inmutable"):
            either._db.execute(sql)
    with pytest.raises(sqlite3.IntegrityError, match="inmutable"):
        raw(either, "a", verb="INSERT OR REPLACE")


def test_foreign_connection_cannot_replace_or_add_rows(either, tmp_path):
    raw(either, "a")
    path = either._db.execute("PRAGMA database_list").fetchone()[2]
    either._db = sqlite3.connect(path, isolation_level=None)  # sin recursive_triggers
    before = either._db.execute("SELECT * FROM trades").fetchall()
    with pytest.raises(sqlite3.IntegrityError, match="inmutable"):
        raw(either, "a", cantidad="9", verb="INSERT OR REPLACE")
    with pytest.raises(sqlite3.IntegrityError, match="inmutable"):
        either._db.execute(
            "INSERT OR REPLACE INTO trades(id, fecha_utc, fecha_mxn, activo, accion, cantidad, "
            "precio_usdt, monto_usdt, tc_mxn_usd, monto_mxn, exchange, order_id) "
            "VALUES (1,'x','x','x','BUY',9,1,1,1,1,?,'other')", (either.exchange,))
    for sql in ("INSERT OR REPLACE INTO ledger_meta VALUES ('kind','X')",
                "INSERT INTO ledger_meta VALUES ('extra','X')"):
        with pytest.raises(sqlite3.IntegrityError, match="inmutable"):
            either._db.execute(sql)
    assert either._db.execute("SELECT * FROM trades").fetchall() == before


# TC-FL-004: a tipo de cambio constante, ganancia = (60000 - 50000) x 0.01 USDT en MXN
def test_fifo(paper):
    assert record(paper, "b1", "BUY", "0.01", "50000", tc="18")
    record(paper, "b2", "BUY", "0.01", "55000", tc="18")
    record(paper, "s1", "SELL", "0.01", "60000", tc="18")
    sale = paper.rows()[-1]
    assert sale["costo_acum_mxn"] == D("500") * 18
    assert sale["ganancia_mxn"] == (D("60000") - D("50000")) * D("0.01") * 18


def test_fifo_across_lots_rates_and_summary(paper):
    record(paper, "b1", "BUY", "0.01", "50000", tc="17")
    record(paper, "b2", "BUY", "0.03", "55000", tc="19")
    record(paper, "s1", "SELL", "0.02", "40000", tc="18")
    assert paper.rows()[-1]["costo_acum_mxn"] == D("8500") + D("10450")
    record(paper, "s2", "SELL", "0.02", "60000", tc="18")
    assert paper.rows()[-1]["costo_acum_mxn"] == D("20900")
    assert paper._db.execute("SELECT * FROM resumen_anual").fetchall() == [
        ("2026", -4550 + 700, 2, 1, 1)]
    assert paper._db.execute("SELECT * FROM posicion_abierta").fetchall() == []


# TC-FL-005
def test_open_position(paper):
    record(paper, "b1", "BUY", "0.1", "50000")
    record(paper, "b2", "BUY", "0.2", "50000")
    record(paper, "s1", "SELL", "0.15", "60000")
    assert paper._db.execute("SELECT * FROM posicion_abierta").fetchall() == [
        ("BTC/USDT", 0.15, 135000)]
    record(paper, "s2", "SELL", "0.15", "60000")  # sin residuo de coma flotante
    assert paper._db.execute("SELECT * FROM posicion_abierta").fetchall() == []


def test_open_position_view_on_either(either):
    raw(either, "a", cost="10")
    raw(either, "b", cost="20")
    raw(either, "c", accion="SELL", cost="10")
    assert either._db.execute("SELECT * FROM posicion_abierta").fetchall() == [("BTC/USDT", 0.01, 20)]


# AC-031-2
def test_row_has_all_sat_fields(paper):
    record(paper, "b1", "BUY", "0.00123", "100100.1234567", tc="18.1234567", fee="0.1231231")
    row = paper.rows()[0]
    assert row == {
        "id": 1, "fecha_utc": "2026-12-08T18:00:30.000000+00:00", "fecha_mxn": "2026-12-08",
        "activo": "BTC/USDT", "accion": "BUY", "cantidad": D("0.00123"),
        "precio_usdt": D("100100.123457"), "monto_usdt": D("123.1232"),
        "tc_mxn_usd": D("18.123457"), "monto_mxn": D("2231.4180"),
        "comisiones_mxn": D("2.2314"), "costo_acum_mxn": D("2231.4180"), "ganancia_mxn": None,
        "metodo_costo": "FIFO", "exchange": "PAPER", "order_id": "b1"}
    assert dict(paper._db.execute("SELECT * FROM ledger_meta")) == {
        "kind": "PAPER", "fx_source": "BINANCE_USDTMXN", "fx_fiscal": "NO"}


def test_replayed_fill_uses_candle_time_and_mexico_date(paper):
    now = datetime(2026, 12, 8, 5, 59, tzinfo=timezone.utc)  # 7 dic en México
    candle = now - timedelta(hours=3)
    record(paper, "b1", "BUY", "0.01", "50000", at=now, placed=candle - timedelta(hours=1),
           candle=candle)
    assert paper.rows()[0]["fecha_utc"] == "2026-12-08T02:59:00.000000+00:00"
    assert paper.rows()[0]["fecha_mxn"] == "2026-12-07"


def test_stop_in_the_placement_candle_takes_the_placement_time(paper):
    record(paper, "b1", "BUY", "0.01", "50000")
    assert record(paper, "s1", "SELL", "0.01", "49000", candle=minute(NOW))
    assert paper.rows()[-1]["fecha_utc"] == "2026-12-08T18:00:30.000000+00:00"


def test_2359_operation_recorded_after_midnight(paper):
    at = datetime(2026, 12, 8, 5, 59, 20, tzinfo=timezone.utc)  # 23:59:20 en México
    assert record(paper, "b1", "BUY", "0.01", "50000", at=at,
                  recorded=at + timedelta(minutes=2))  # 00:01
    assert paper.rows()[0]["fecha_mxn"] == "2026-12-07"


@pytest.mark.parametrize("fee", [D("-0.1"), D("NaN"), 0.5, 0, None])
def test_bad_fee_writes_nothing(paper, fee):
    order, fills = execution("b1", "BUY", "0.01", "50000")
    fills = [Fill(**{**fills[0].__dict__, "fee_usdt": fee})]
    with pytest.raises(LedgerError, match="comisión"):
        paper.record_fill(order, fills, Quote(D(18), minute(NOW)), now=NOW + timedelta(minutes=2))
    assert paper.rows() == []


def test_zero_fee_is_allowed(paper):
    assert record(paper, "b1", "BUY", "0.01", "50000", fee="0")


@pytest.mark.parametrize("status,count", [("NEW", 0), ("PARTIALLY_FILLED", 1), ("CANCELED", 1),
                                          ("FILLED", 0), ("FILLED", 2)])
def test_only_a_single_confirmed_fill(paper, status, count):
    order, fills = execution("b1", "BUY", "0.01", "50000")
    order = Order(**{**order.__dict__, "status": status})
    with pytest.raises(UnsupportedFills):
        paper.record_fill(order, fills * count, Quote(D(18), minute(NOW)), now=NOW)
    assert paper.rows() == []


def test_fill_must_match_order(paper):
    order, _ = execution("b1", "BUY", "0.01", "50000")
    _, other = execution("b1", "BUY", "0.005", "50000")
    with pytest.raises(LedgerError):
        paper.record_fill(order, other, Quote(D(18), minute(NOW)), now=NOW)


def test_idempotent_replay_and_conflict(paper):
    record(paper, "b1", "BUY", "0.01", "50000")
    args = execution("b1", "BUY", "0.01", "50000")
    assert paper.record_fill(*args, None, now=NOW + timedelta(days=2)) is False
    for changed in ({"price": "50001"}, {"qty": "0.02"}, {"fee": "1"},
                    {"at": NOW + timedelta(seconds=1)}):
        kw = {"qty": "0.01", "price": "50000", **changed}
        with pytest.raises(LedgerError, match="otros datos"):
            record(paper, "b1", "BUY", kw.pop("qty"), kw.pop("price"), **kw)
    assert len(paper.rows()) == 1


def test_sale_without_lots_and_out_of_order(paper):
    with pytest.raises(LedgerError, match="sin compras"):
        record(paper, "s0", "SELL", "0.01", "50000")
    record(paper, "b1", "BUY", "0.01", "50000")
    with pytest.raises(LedgerError, match="sin compras"):
        record(paper, "s1", "SELL", "0.02", "50000")
    with pytest.raises(LedgerError, match="anterior"):
        record(paper, "b2", "BUY", "0.01", "50000", at=NOW - timedelta(minutes=2))
    assert len(paper.rows()) == 1


OP = NOW.replace(second=0)  # minuto de la operación
LATER = NOW + timedelta(minutes=2)


@pytest.mark.parametrize("fx", [
    None, Quote(D(18), OP - timedelta(minutes=5)), Quote(D(18), OP + timedelta(minutes=1)),
    Quote(D(18), NOW), Quote(D(0), OP), Quote(D("NaN"), OP), Quote(18.0, OP),
    Quote(D(18), OP.replace(tzinfo=None)),
])
def test_bad_fx_writes_nothing(paper, fx):
    with pytest.raises(DataUnavailable):
        paper.record_fill(*execution("b1", "BUY", "0.01", "50000"), fx, now=LATER)
    assert paper.rows() == []


def test_fx_is_checked_against_the_operation_not_the_recording(paper):
    args = execution("b1", "BUY", "0.01", "50000")
    with pytest.raises(DataUnavailable, match="no ha cerrado"):
        paper.record_fill(*args, Quote(D(18), OP), now=NOW)
    with pytest.raises(DataUnavailable, match="no corresponde"):
        paper.record_fill(*args, Quote(D(18), NOW.replace(second=0) + timedelta(days=1)),
                          now=NOW + timedelta(days=1, minutes=2))
    assert paper.record_fill(*args, Quote(D(18), OP - timedelta(minutes=4)),
                             now=NOW + timedelta(days=1))


def test_unstorable_values_write_nothing(paper):
    for qty, price in (("0.000000001", "50000"), ("1", "1000000000000")):
        with pytest.raises(LedgerError):
            record(paper, "b1", "BUY", qty, price)
    assert paper.rows() == []


# AC-031-3
def test_paper_never_touches_the_real_ledger(tmp_path):
    real = tmp_path / "trades.db"
    for name in ("trades.db", "TRADES.DB"):
        with pytest.raises(LedgerError):
            FiscalLedger(tmp_path / name, kind="PAPER")
    assert not real.exists()
    ledger = FiscalLedger(real, kind="REAL")
    with pytest.raises(LedgerError, match="BANXICO"):
        record(ledger, "b1", "BUY", "0.01", "50000")
    ledger.exchange = "PAPER"
    with pytest.raises(sqlite3.IntegrityError, match="incompatible"):
        raw(ledger, "p")
    ledger.close()
    (tmp_path / "link.db").symlink_to(real)
    (tmp_path / "hard.db").hardlink_to(real)
    before = real.read_bytes()
    for name in ("link.db", "hard.db"):
        with pytest.raises(LedgerError):
            FiscalLedger(tmp_path / name, kind="PAPER")
    assert real.read_bytes() == before


def test_paper_refuses_a_hardlink_to_an_empty_real_ledger(tmp_path):
    real = tmp_path / "trades.db"
    real.touch()
    (tmp_path / "hard.db").hardlink_to(real)
    with pytest.raises(LedgerError, match="enlaces duros"):
        FiscalLedger(tmp_path / "hard.db", kind="PAPER")
    assert real.stat().st_size == 0


def test_kind_is_fixed_and_foreign_databases_are_refused(tmp_path):
    FiscalLedger(tmp_path / "p.db", kind="PAPER").close()
    FiscalLedger(tmp_path / "p.db", kind="PAPER").close()
    with pytest.raises(LedgerError):
        FiscalLedger(tmp_path / "p.db", kind="REAL")
    db = sqlite3.connect(tmp_path / "state.db")
    db.execute("CREATE TABLE operations (x)")
    db.close()
    with pytest.raises(LedgerError):
        FiscalLedger(tmp_path / "state.db", kind="PAPER")


def test_paper_ledger_rejects_non_paper_rows(paper):
    paper.exchange = "Binance"
    with pytest.raises(sqlite3.IntegrityError, match="incompatible"):
        raw(paper, "b")


# AC-031-4
def _imports(path, root):
    """Nombres absolutos importados, resolviendo importaciones relativas."""
    package = ["swingpilot", *path.relative_to(root).parts[:-1]]
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            yield from (a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = package[:len(package) - node.level + 1] if node.level else []
            module = ".".join([*base, *([node.module] if node.module else [])])
            yield module
            yield from (f"{module}.{a.name}" for a in node.names)


def _uses(names, package):
    return any(n == package or n.startswith(package + ".") for n in names)


def test_no_llm_component_reaches_the_ledger():
    root = SRC / "swingpilot"
    llm_side = ("ai", "contracts", "telegram", "ml", "research")
    for path in root.rglob("*.py"):
        names = list(_imports(path, root))
        top = path.relative_to(root).parts[0]
        if top in llm_side or _uses(names, "swingpilot.ai"):
            assert not _uses(names, "swingpilot.fiscal"), path
        if top == "fiscal":
            assert not _uses(names, "swingpilot.ai"), path
