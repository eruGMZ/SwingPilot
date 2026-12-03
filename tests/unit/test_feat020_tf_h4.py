"""FEAT-020 (AC-020-8): piloto TF H4 RESEARCH y stop por distancia (DEC-031 anexo p.3–6).
Solo datos sintéticos."""
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_engines import e1, market, regs  # noqa: E402,F401

from swingpilot.engines.ml import MLEngine  # noqa: E402
from swingpilot.engines.regime import RegimeEngine  # noqa: E402
from swingpilot.engines.strategy import OpenPosition, StrategyEngine  # noqa: E402
from swingpilot.research import tf_h4 as T  # noqa: E402
from swingpilot.research.backtest import SLIPPAGE, EntrySignal, Position, run_backtest  # noqa: E402
from swingpilot.research.indicators import atr  # noqa: E402

H4 = T.H4_MS
T0 = int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
CFG = T.build_config("A")
K = 2.0


def trend(n, slope=0.5):
    c = 100 + slope * np.arange(n, dtype=float)
    return pd.DataFrame({"open_time": T0 + H4 * np.arange(n), "open": c - 0.3, "high": c + 1.0,
                         "low": c - 1.0, "close": c})


def nan_rows(df, idx):
    df = df.copy()
    df.loc[list(idx), ["open", "high", "low", "close"]] = np.nan
    return df


def entry_idx(df, tr):
    return int(np.flatnonzero(df["open_time"].to_numpy() == tr.entry_time)[0])


def always_signal(monkeypatch):
    monkeypatch.setattr(T, "_indicators", lambda seg: (0.0, 100.0, 1.0))


def dip_every_bar(n):
    """Cada vela toca open − 2·1 (stop en la vela de entrada): una entrada por vela."""
    df = trend(n, 0.0)
    df["low"] = df["open"] - 5.0
    return df


# ------------------------------------------------------- backtest: stop por distancia (p.3)
class Once:
    def __init__(self, sig, at=0):
        self.sig, self.at = sig, at

    def entry_signal(self, b, i):
        return self.sig if i == self.at else None

    def exit_signal(self, b, i, p):
        return False

    def trailing_stop(self, b, i, p):
        return None


def _bt(sig):
    return run_backtest(trend(5), Once(sig))


def test_stop_distance_resolves_against_entry_open_without_slippage():
    df = trend(5)
    r = run_backtest(df, Once(EntrySignal(None, stop_distance=3.0)))
    assert r.trades[0].initial_stop == pytest.approx(df["open"][1] - 3.0)
    assert r.invalid_signals == 0


@pytest.mark.parametrize("sig", [EntrySignal(90.0, stop_distance=3.0), EntrySignal(None),
                                 EntrySignal(None, stop_distance=0.0), EntrySignal(None, stop_distance=-1.0),
                                 EntrySignal(None, stop_distance=math.nan), EntrySignal(None, stop_distance=math.inf),
                                 EntrySignal(None, stop_distance=True), EntrySignal(None, stop_distance=1e9)])
def test_stop_distance_fail_closed(sig):
    r = _bt(sig)
    assert (r.invalid_signals, r.trades) == (1, [])


def test_stop_price_path_unchanged():
    r = _bt(EntrySignal(95.0))
    assert r.trades[0].initial_stop == 95.0 and r.invalid_signals == 0


# ------------------------------------------------------- configuración §6
@pytest.mark.parametrize("cid,thr,k", [("A", 25, 2.0), ("B", 20, 2.0), ("C", 25, 1.5), ("D", 25, 3.0)])
def test_config_schema(cid, thr, k):
    c = T.build_config(cid)
    assert set(c) == {"config_id", "entry", "exit", "signal_timeframe", "strategy_family", "warmup_bars"}
    assert c["entry"] == {"adx_comparison": "gt", "adx_period": 14, "adx_threshold": thr, "ema_period": 200,
                          "fill": "next_bar_open"}
    assert c["exit"] == {"atr_multiplier": k, "atr_period": 14, "signal_reversal_exit": False,
                         "stop": "trailing_ratchet_close"}
    assert (c["signal_timeframe"], c["strategy_family"], c["warmup_bars"]) == ("H4", "TREND_FOLLOWING", 200)
    assert T.validate_config(c) == (thr, k)


@pytest.mark.parametrize("mut", [lambda c: c["exit"].update(atr_multiplier=2.5),
                                 lambda c: c.update(config_id="E"), lambda c: c.update(extra=1),
                                 lambda c: c["exit"].update(signal_reversal_exit=True)])
def test_config_tampering_rejected(mut):
    c = T.build_config("A")
    mut(c)
    with pytest.raises(ValueError):
        T.TrendFollowingH4Logic(c)


# ------------------------------------------------------- reglas de la estrategia
def test_warmup_entry_and_end_of_data_one_position():
    df = trend(300)
    res, gaps = T.run_tf_h4(df, CFG)
    assert len(res.trades) == 1 and gaps == [False]
    tr = res.trades[0]
    assert entry_idx(df, tr) == 200                         # señal en 199 (200 velas válidas)
    assert tr.exit_reason == "END_OF_DATA" and tr.exit_time == df["open_time"].iloc[-1]


def test_no_entry_with_199_valid_bars():
    assert T.run_tf_h4(trend(200), CFG)[0].trades == []    # señal en 199 sin vela 200


def test_initial_stop_can_trigger_in_entry_bar():
    df = trend(260)
    df.loc[200, "low"] = df["open"][200] - 50
    tr = T.run_tf_h4(df, CFG)[0].trades[0]
    a = atr(df["high"][:200], df["low"][:200], df["close"][:200], 14).iloc[-1]
    assert tr.exit_time == tr.entry_time and tr.exit_reason == "STOP"
    assert tr.initial_stop == pytest.approx(df["open"][200] - K * a)


def test_ratchet_effective_next_bar():
    df = trend(260)
    seg = df.iloc[:230]
    s229 = seg["close"].iloc[-1] - K * atr(seg["high"], seg["low"], seg["close"], 14).iloc[-1]
    df.loc[230, "low"] = s229 - 0.01                        # solo el stop fijado al cierre de 229 lo toca
    tr = T.run_tf_h4(df, CFG)[0].trades[0]
    assert tr.exit_time == df["open_time"][230] and tr.exit_reason == "STOP"
    assert tr.exit_price == pytest.approx(s229 * (1 - SLIPPAGE))


def test_ratchet_only_up_and_no_exit_signal():
    lg = T.TrendFollowingH4Logic(CFG)
    df = trend(250)
    p = Position(0, 0, 1.0, 1.0, 10_000.0, None)
    assert lg.trailing_stop(df, 249, p) == 10_000.0 and lg.exit_signal(df, 249, p) is False


def test_adx_strict_and_close_above_ema(monkeypatch):
    lg = T.TrendFollowingH4Logic(CFG)
    df = trend(210)
    for ind, ok in [((0.0, 25.0, 1.0), False), ((0.0, 25.0001, 1.0), True),
                    ((df["close"][205], 30.0, 1.0), False)]:
        monkeypatch.setattr(T, "_indicators", lambda seg, v=ind: v)
        lg._signals.clear()
        assert (lg.entry_signal(df.iloc[:206], 205) is not None) is ok


def test_max_8_executed_entries_per_utc_month_by_entry_bar(monkeypatch):
    always_signal(monkeypatch)
    df = dip_every_bar(600)
    res, _ = T.run_tf_h4(df, CFG)
    months = pd.Series([T._month(t.entry_time) for t in res.trades]).value_counts()
    assert len(months) >= 3 and (months == 8).all()
    assert all(t.exit_time == t.entry_time for t in res.trades)   # una posición a la vez


def test_cap_counts_only_executed_entries(monkeypatch):
    always_signal(monkeypatch)
    df = nan_rows(dip_every_bar(260), [])
    lg = T.TrendFollowingH4Logic(CFG)
    lg._signals = [(j, 2.0) for j in range(200, 208)] + [(208, 1e9)]   # la última no ejecutable
    lg._last_i = 208
    m = T._month(int(df["open_time"][210]))
    assert lg._executed_in_month(df.iloc[:211], 210, m) == 8
    lg._signals[0] = (200, 1e9)
    assert lg._executed_in_month(df.iloc[:211], 210, m) == 7


def test_gap_without_position_restarts_warmup(monkeypatch):
    always_signal(monkeypatch)
    df = nan_rows(dip_every_bar(560), [300])
    res, gaps = T.run_tf_h4(df, CFG)
    after = [entry_idx(df, t) for t in res.trades if entry_idx(df, t) > 300]
    assert min(after) == 501 and not any(gaps)


def test_gap_with_position_keeps_stop_and_flags(monkeypatch):
    df = nan_rows(trend(300), [250, 251, 252])
    res, gaps = T.run_tf_h4(df, CFG)
    tr = res.trades[0]
    assert entry_idx(df, tr) == 200 and tr.exit_reason == "END_OF_DATA" and gaps == [True]
    lg = T.TrendFollowingH4Logic(CFG)
    p = Position(200, 0, 1.0, 1.0, 50.0, None)
    assert lg.trailing_stop(df.iloc[:260], 259, p) is None        # 7 velas en el tramo: sin ATR14
    assert lg.trailing_stop(df.iloc[:270], 269, p) is not None


def test_gap_with_position_stop_applied_on_first_valid_bar():
    df = nan_rows(trend(300), [250, 251])
    df.loc[252, ["open", "low"]] = [50.0, 49.0]
    res, gaps = T.run_tf_h4(df, CFG)
    tr = res.trades[0]
    assert tr.exit_reason == "STOP_GAP" and tr.exit_time == df["open_time"][252] and gaps == [True]


def test_truncation_no_look_ahead():
    base = trend(320, 0.3)
    base.loc[260:, "close"] = base["close"][260:] + np.sin(np.arange(60)) * 4
    full = T.run_tf_h4(base, CFG)[0].trades
    alt = base.copy()
    alt.loc[280:, ["open", "high", "low", "close"]] = 1.0
    alt.loc[280:, "high"] = 2.0
    for m in (230, 260, 280):
        cut = T.run_tf_h4(base.iloc[:m], CFG)[0].trades
        done = [t for t in full if t.exit_time < base["open_time"][m - 1]]
        assert [t for t in cut if t.exit_reason != "END_OF_DATA"] == done
    changed = T.run_tf_h4(alt, CFG)[0].trades
    early = [t for t in full if t.exit_time < base["open_time"][280]]
    assert changed[: len(early)] == early


# ------------------------------------------------------- motor: RESEARCH excluida en Paper/Live
def _run(regs, mode):
    mk = market()
    req = e1(mk)
    r, _ = RegimeEngine(None).run(req, mk)
    m = MLEngine(regs[1]).run(req, mk)
    s = T.TrendFollowingH4Strategy(CFG)
    assert (s.status, s.experiment_ref, s.family, s.signal_timeframe) == ("RESEARCH", None, "TREND_FOLLOWING", "H4")
    return StrategyEngine([s]).run(r, m, mk, mode=mode)[-1]["payload"]


@pytest.mark.parametrize("mode", ["PAPER", "LIVE"])
def test_research_excluded_in_paper_live(regs, mode):
    p = _run(regs, mode)
    assert (p["reason_code"], p["reason_detail"]) == ("NO_APPROVED_STRATEGY", "NONE_APPROVED")


def test_research_included_in_research_mode(regs):
    p = _run(regs, "RESEARCH")
    assert p["result_status"] == "COMPLETED" and p.get("reason_code") != "NO_APPROVED_STRATEGY"
    assert any(e["strategy_id"] == "TF_H4_A" for e in p["evaluated_strategies"])


def test_definition_trailing_only_up():
    s = T.TrendFollowingH4Strategy(CFG)
    mk = market()
    assert s.trailing_stop(mk, OpenPosition(None, s.strategy_id, s.version, 1e9)) is None
    assert s.trailing_stop(mk, OpenPosition(None, s.strategy_id, s.version, 1.0)).requested_stop > 1.0
    assert s.evaluate_exit(mk, None) is None


# ------------------------------------------------------- QA FEAT-020 (Opus): O1, O2, pruebas a–c
def test_cap_month_boundary_counts_entry_in_next_month(monkeypatch):
    """Enero lleno (8 entradas); la señal de las 20:00 UTC del 31 de enero entra el 1 de febrero a las
    00:00 y cuenta en febrero, así que no la bloquea el límite de enero."""
    always_signal(monkeypatch)
    start = int(datetime(2026, 1, 30, 0, tzinfo=timezone.utc).timestamp() * 1000) - 199 * H4   # 1.ª señal 30-ene 00:00
    df = dip_every_bar(260)
    df["open_time"] = start + H4 * np.arange(len(df))
    res, _ = T.run_tf_h4(df, CFG)
    months = [T._month(tr.entry_time) for tr in res.trades]
    assert months.count((2026, 1)) == 8 and months.count((2026, 2)) == 8
    feb1 = int(datetime(2026, 2, 1, 0, tzinfo=timezone.utc).timestamp() * 1000)
    assert min(tr.entry_time for tr in res.trades if T._month(tr.entry_time) == (2026, 2)) == feb1


def test_gap_affected_false_for_nan_at_entry_or_after_exit():
    df = trend(10)
    from swingpilot.research.backtest import Trade
    tr = Trade(int(df["open_time"][3]), int(df["open_time"][6]), 1.0, 1.0, 0.5, "STOP", 0.0, 0.0, 0.0)
    assert not T.gap_affected(tr, nan_rows(df, [3]))              # NaN exactamente en entry_time
    assert not T.gap_affected(tr, nan_rows(df, [7, 8]))           # NaN después de exit_time
    assert T.gap_affected(tr, nan_rows(df, [6]))                  # NaN en exit_time: afectada


def test_instance_reuse_on_new_series_resets_cap_state(monkeypatch):
    """O1: reutilizar la instancia en una serie distinta cuyo primer índice evaluado supera el último
    de la ejecución anterior (modo ventana con contexto) no arrastra señales antiguas al límite."""
    always_signal(monkeypatch)
    logic = T.TrendFollowingH4Logic(CFG)
    first = run_backtest(dip_every_bar(210), logic)               # último índice 209
    full = dip_every_bar(400)
    base = int(datetime(2028, 5, 1, tzinfo=timezone.utc).timestamp() * 1000) - 200 * H4
    full["open_time"] = base + H4 * np.arange(len(full))         # serie distinta; índices 200–309 en mayo
    ctx, win = full.iloc[:300].reset_index(drop=True), full.iloc[300:].reset_index(drop=True)
    reused = run_backtest(win, logic, context=ctx)                # primer índice evaluado 300 > 209
    fresh = run_backtest(win, T.TrendFollowingH4Logic(CFG), context=ctx)
    assert len(first.trades) > 0 and len(fresh.trades) > 0
    assert [t.entry_time for t in reused.trades] == [t.entry_time for t in fresh.trades]


def test_run_tf_h4_rejects_irregular_grid():
    df = trend(250).drop(index=[100]).reset_index(drop=True)      # hueco como fila ausente
    with pytest.raises(ValueError, match="rejilla H4 irregular"):
        T.run_tf_h4(df, CFG)


def test_ema_sma_seed_matches_manual_reference():
    """P04 (DEC-031 §1): EMA200 sembrada con la media simple de las 200 primeras; referencia manual."""
    rng = np.random.default_rng(7)
    c = pd.Series(100 + np.cumsum(rng.normal(0, 1, 260)))
    e = c[:200].mean()
    for v in c[200:]:
        e = (2 / 201) * v + (1 - 2 / 201) * e
    assert T.ema_sma_seed(c, 200) == pytest.approx(e, rel=1e-12)
    assert T.ema_sma_seed(c[:200], 200) == pytest.approx(c[:200].mean(), rel=1e-12)   # justo n velas
    assert math.isnan(T.ema_sma_seed(c[:199], 200))
    from swingpilot.research.indicators import ema
    assert abs(ema(c, 200).iloc[-1] - e) > 1e-6                      # la siembra de pandas difiere


def test_wilder_indicators_seed_effect_negligible_after_warmup():
    """ATR/ADX de `indicators` (siembra con el primer valor): tras el calentamiento de 200 velas la
    diferencia con la siembra por media simple de Wilder es despreciable (< 1e-6 relativo)."""
    rng = np.random.default_rng(11)
    c = 100 + np.cumsum(rng.normal(0, 1, 260))
    df = pd.DataFrame({"high": c + rng.uniform(0.5, 2, 260), "low": c - rng.uniform(0.5, 2, 260), "close": c})
    from swingpilot.research.indicators import true_range
    tr = true_range(df["high"], df["low"], df["close"]).to_numpy()
    w = tr[:14].mean()
    for v in tr[14:]:
        w = w + (v - w) / 14
    assert atr(df["high"], df["low"], df["close"], 14).iloc[-1] == pytest.approx(w, rel=1e-6)


def test_adx_matches_manual_wilder_reference():
    """QA FEAT-020 (e): ADX14 de `indicators.adx` contra una implementación manual de la convención
    declarada (Wilder α = 1/14, siembra con el primer valor válido, DX suavizado otra vez)."""
    from swingpilot.research.indicators import adx as adx_
    rng = np.random.default_rng(3)
    c = 100 + np.cumsum(rng.normal(0, 1, 260))
    h, lo = c + rng.uniform(0.5, 2, 260), c - rng.uniform(0.5, 2, 260)

    def smooth(x, n=14):
        out, y, seen = [], None, 0
        for v in x:
            if v is None or (isinstance(v, float) and math.isnan(v)):
                out.append(float("nan"))
                continue
            y = v if y is None else y + (v - y) / n
            seen += 1
            out.append(y if seen >= n else float("nan"))
        return out

    tr = [h[0] - lo[0]] + [max(h[i] - lo[i], abs(h[i] - c[i - 1]), abs(lo[i] - c[i - 1])) for i in range(1, 260)]
    pdm, mdm = [float("nan")], [float("nan")]
    for i in range(1, 260):
        up, dn = h[i] - h[i - 1], lo[i - 1] - lo[i]
        pdm.append(up if (up > dn and up > 0) else 0.0)
        mdm.append(dn if (dn > up and dn > 0) else 0.0)
    trs, ps, ms = smooth(tr), smooth(pdm), smooth(mdm)
    dx = []
    for t_, p_, m_ in zip(trs, ps, ms):
        if any(math.isnan(v) for v in (t_, p_, m_)) or p_ + m_ == 0:
            dx.append(float("nan"))
        else:
            pdi, mdi = 100 * p_ / t_, 100 * m_ / t_
            dx.append(100 * abs(pdi - mdi) / (pdi + mdi))
    ref = smooth(dx)[-1]
    got = adx_(pd.Series(h), pd.Series(lo), pd.Series(c), 14).iloc[-1]
    assert got == pytest.approx(ref, rel=1e-9)
