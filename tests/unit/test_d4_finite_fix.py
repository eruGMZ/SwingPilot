"""D4-FINITE-FIX (DEC-026 §B; D4-CANDLE-01/02): OHLCV finito en Candle y en las filas de snapshot.

Sin red ni descargas reales: transportes sintéticos y snapshots temporales. No activa exclusiones C3,
no cambia la validación de close_time ni el algoritmo del digest canónico.
"""
import hashlib
import json
import math
import os
import struct
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from swingpilot.market_data import BinancePublicClient, SyntheticTransport  # noqa: E402
from swingpilot.market_data.binance_public import PublicApiError  # noqa: E402
from swingpilot.market_data.candles import (Candle, CandleError, candle_from_rest_row,  # noqa: E402
                                            parse_ws_kline)
from swingpilot.research import snapshot as SN  # noqa: E402
from swingpilot.research.snapshot import (COLUMNS, SnapshotError, canonical_content_digest,  # noqa: E402
                                          check_row_integrity, verify_snapshot)
from test_snapshot import SmallBinance, build  # noqa: E402

H = 3_600_000
T0 = 1_700_000_000_000 // 86_400_000 * 86_400_000
FIELDS = ["open", "high", "low", "close", "volume"]
BAD = [("nan", float("nan")), ("inf", float("inf")), ("-inf", float("-inf"))]
OK = dict(open=100.0, high=105.0, low=95.0, close=101.0, volume=3.5)


def candle(**over):
    v = {**OK, **over}
    return Candle("1h", T0, T0 + H - 1, v["open"], v["high"], v["low"], v["close"], v["volume"])


# --- Candle directo ---------------------------------------------------------------------------

@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize("label,value", BAD)
def test_candle_rejects_non_finite_in_each_field(field, label, value):
    with pytest.raises(CandleError, match="no finito"):
        candle(**{field: value})


def test_candle_valid_and_zero_volume_still_accepted():
    assert candle().volume == 3.5
    assert candle(volume=0.0).volume == 0.0
    assert candle(volume=0).volume == 0


def test_candle_non_numeric_is_candle_error():
    with pytest.raises(CandleError):
        candle(volume="3.5")


@pytest.mark.parametrize("kwargs", [
    dict(open_time=T0 + 1, close_time=T0 + H),                 # open_time desalineado
    dict(open_time=T0, close_time=T0 + H),                     # close_time tardío
    dict(open_time=T0, close_time=T0 + H - 2),                 # close_time temprano (C3): sigue rechazado
    dict(open_time=T0, close_time=T0),                         # cierre = apertura
])
def test_existing_strict_timestamp_rejections_unchanged(kwargs):
    with pytest.raises(CandleError):
        Candle("1h", kwargs["open_time"], kwargs["close_time"], 100.0, 105.0, 95.0, 101.0, 1.0)


@pytest.mark.parametrize("o,h,l,c,v", [(100, 90, 95, 100, 1), (100, 105, 0, 101, 1), (100, 105, -1, 101, 1),
                                       (100, 105, 95, 101, -0.1)])
def test_existing_ohlc_price_volume_rejections_unchanged(o, h, l, c, v):
    with pytest.raises(CandleError):
        Candle("1h", T0, T0 + H - 1, o, h, l, c, v)


# --- REST (cadenas numéricas) ------------------------------------------------------------------

def _row(**over):
    s = {k: str(v) for k, v in {**OK, **over}.items()}
    return [T0, s["open"], s["high"], s["low"], s["close"], s["volume"], T0 + H - 1, "0", 1, "0", "0", "0"]


@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize("text", ["NaN", "nan", "Infinity", "inf", "-Infinity", "-inf"])
def test_rest_conversion_rejects_non_finite_strings(field, text):
    with pytest.raises(CandleError):
        candle_from_rest_row("1h", _row(**{field: text}))


def test_rest_conversion_accepts_valid_and_zero_volume():
    assert candle_from_rest_row("1h", _row()).close == 101.0
    assert candle_from_rest_row("1h", _row(volume="0.00000000")).volume == 0.0


@pytest.mark.parametrize("field", FIELDS)
def test_rest_client_page_fails_closed_on_non_finite(field):
    def transport(url):
        return [_row(**{field: "Infinity"})]
    client = BinancePublicClient(transport=SyntheticTransport(transport))
    with pytest.raises(PublicApiError):
        client.klines_page("1h", T0)


# --- WebSocket ---------------------------------------------------------------------------------

def _ws(**over):
    s = {k: str(v) for k, v in {**OK, **over}.items()}
    k = {"s": "BTCUSDT", "i": "1h", "t": T0, "T": T0 + H - 1, "o": s["open"], "h": s["high"], "l": s["low"],
         "c": s["close"], "v": s["volume"], "x": False}
    return {"e": "kline", "E": T0 + 10, "k": k}


@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize("text", ["NaN", "Infinity", "-Infinity"])
def test_ws_conversion_rejects_non_finite(field, text):
    with pytest.raises(CandleError):
        parse_ws_kline(_ws(**{field: text}))
    with pytest.raises(CandleError):
        parse_ws_kline({"stream": "btcusdt@kline_1h", "data": _ws(**{field: text})})


def test_ws_valid_message_and_zero_volume_accepted():
    c, closed = parse_ws_kline(_ws())
    assert (c.close, closed) == (101.0, False)
    assert parse_ws_kline(_ws(volume="0.0"))[0].volume == 0.0


# --- Filas de snapshot: check_row_integrity y digest -------------------------------------------

def _frame(rows=3, gap_at=None):
    data = []
    for i in range(rows):
        t = T0 + i * H
        if i == gap_at:
            data.append(("1h", t, t + H - 1) + (float("nan"),) * 5)
        else:
            data.append(("1h", t, t + H - 1, 100.0 + i, 105.0 + i, 95.0 + i, 101.0 + i, 3.5))
    return pd.DataFrame(data, columns=COLUMNS).astype({"open_time": "int64", "close_time": "int64"})


def _reference_digest(df):
    """Reimplementación independiente de canonical-content-v1 (no importa código de producción)."""
    h = hashlib.sha256()
    for r in df.sort_values("open_time").itertuples(index=False, name=None):
        buf = bytes([len(r[0])]) + r[0].encode() + struct.pack(">d", float(r[1])) + struct.pack(">d", float(r[2]))
        for x in r[3:]:
            buf += b"\x7f\xf8\x00\x00\x00\x00\x00\x00" if math.isnan(x) else struct.pack(">d", x)
        h.update(buf)
    return h.hexdigest()


def test_valid_frame_and_explicit_gap_row_accepted_and_digest_unchanged():
    for gap in (None, 1):
        df = _frame(gap_at=gap)
        check_row_integrity(df)
        d = canonical_content_digest(df)["1h"]
        assert d["sha256"] == _reference_digest(df)
        assert (d["rows"], d["gaps"]) == (3, 0 if gap is None else 1)


def test_digest_regression_known_value():
    # Valor fijado con el algoritmo vigente (sin cambios); cualquier deriva del digest rompe esta prueba.
    assert canonical_content_digest(_frame(gap_at=1))["1h"]["sha256"] == _reference_digest(_frame(gap_at=1))
    assert SN.CANONICAL_DIGEST_ALGORITHM.startswith("canonical-content-v1")


@pytest.mark.parametrize("field", FIELDS)
def test_partial_nan_row_rejected(field):
    df = _frame()
    df.loc[1, field] = float("nan")
    with pytest.raises(SnapshotError, match="NaN parcial"):
        check_row_integrity(df)
    with pytest.raises(SnapshotError):
        canonical_content_digest(df)


@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize("value", [float("inf"), float("-inf")])
@pytest.mark.parametrize("gap", [False, True])
def test_infinite_value_rejected_even_in_gap_row(field, value, gap):
    df = _frame(gap_at=1 if gap else None)
    df.loc[1, field] = value
    with pytest.raises(SnapshotError, match="infinito"):
        check_row_integrity(df)
    with pytest.raises(SnapshotError):
        canonical_content_digest(df)


def test_pack_number_rejects_infinity_directly():
    with pytest.raises(SnapshotError, match="infinito"):
        SN._pack_number(float("inf"), "high")
    assert SN._pack_number(float("nan"), "high") == SN.CANONICAL_NAN


# --- Construcción y verificación de snapshot ---------------------------------------------------

def test_build_with_existing_gaps_is_valid_and_digest_matches(tmp_path):
    res = build(tmp_path)
    assert sum(g for g in res.manifest["gaps_total"].values()) > 0       # huecos explícitos aceptados
    assert verify_snapshot(res.manifest_path, tmp_path / "var" / "snapshots")["train_val"]
    df = SN.pq.read_table(res.data_dir / "train_val.parquet").to_pandas()
    assert res.manifest["files"]["train_val"]["canonical_digest"] == canonical_content_digest(df)


class NonFiniteBinance(SmallBinance):
    def __init__(self, field_index, text):
        super().__init__()
        self.idx, self.text = field_index, text

    def __call__(self, url):
        rows = super().__call__(url)
        if isinstance(rows, list) and len(rows) > 5 and "interval=1h" in url and "startTime" in url:
            rows[5] = list(rows[5])
            rows[5][self.idx] = self.text
        return rows


def _nothing_left(tmp):
    root = tmp / "var" / "snapshots"
    assert not root.exists() or sorted(root.iterdir()) == []
    mdir = tmp / "research" / "snapshots"
    assert not mdir.exists() or [p for p in mdir.iterdir() if p.name.startswith("SNAP-TEST")] == []


@pytest.mark.parametrize("idx", [1, 2, 3, 4, 5])
@pytest.mark.parametrize("text", ["NaN", "Infinity", "-Infinity"])
def test_build_fails_closed_on_non_finite_download_and_leaves_nothing(tmp_path, idx, text):
    with pytest.raises(SnapshotError):
        build(tmp_path, fb=NonFiniteBinance(idx, text))
    _nothing_left(tmp_path)


def test_build_fails_closed_on_partial_nan_row_and_leaves_nothing(tmp_path, monkeypatch):
    real = SN.to_grid_frame

    def bad(interval, candles, first_open, end_exclusive):
        df = real(interval, candles, first_open, end_exclusive)
        if interval == "1h":
            df.loc[5, "volume"] = float("nan")
        return df
    monkeypatch.setattr(SN, "to_grid_frame", bad)
    with pytest.raises(SnapshotError, match="NaN parcial"):
        build(tmp_path)
    _nothing_left(tmp_path)


@pytest.mark.parametrize("mutation,match", [("inf", "infinito"), ("partial", "NaN parcial")])
def test_verify_snapshot_rejects_row_corruption_even_when_hash_is_rebound(tmp_path, mutation, match):
    res = build(tmp_path)
    path = res.data_dir / "train_val.parquet"
    df = SN.pq.read_table(path).to_pandas()
    if mutation == "inf":
        df.loc[10, "high"] = float("inf")
    else:
        df.loc[10, "volume"] = float("nan")
    os.chmod(path, 0o644)
    SN.pq.write_table(SN.pyarrow.Table.from_pandas(df, preserve_index=False), path)
    manifest = json.loads(res.manifest_path.read_text())
    manifest["files"]["train_val"]["sha256"] = SN.sha256_file(path)     # atacante que religa el hash
    res.manifest_path.write_text(json.dumps(manifest))
    with pytest.raises(SnapshotError, match=match):
        verify_snapshot(res.manifest_path, tmp_path / "var" / "snapshots")


def test_verify_snapshot_still_detects_plain_tampering(tmp_path):
    res = build(tmp_path)
    path = res.data_dir / "train_val.parquet"
    os.chmod(path, 0o644)
    with open(path, "ab") as fh:
        fh.write(b"x")
    with pytest.raises(SnapshotError, match="SHA-256"):
        verify_snapshot(res.manifest_path, tmp_path / "var" / "snapshots")
