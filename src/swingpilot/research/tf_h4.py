"""Piloto Trend Following H4 — estrategia RESEARCH (FEAT-020, solo AC-020-8; DEC-029, DEC-030,
DEC-031 §1 y anexo p.3–6; WP-1 preregistro borrador §0, §3, §4, §6).

Reglas (vela H4 cerrada t):
- Señal: close[t] > EMA200[t] y ADX14[t] (Wilder) > umbral (estricto).
- Entrada a open[t+1]; stop inicial open[t+1] − k·ATR14[t] (Wilder), expresado como
  `stop_distance` (lo resuelve `run_backtest`; puede tocarse en la propia vela de entrada).
- Trailing: en cada cierre, max(stop, close − k·ATR14); rige desde la vela siguiente; solo sube.
- Sin otra salida (sin salida por inversión de señal); END_OF_DATA al final de los datos.
- Calentamiento: indicadores sobre el tramo contiguo de velas válidas desde el último hueco
  (sin arrastrar la recursión a través de NaN); sin entradas hasta 200 velas válidas en el tramo.
  Con posición abierta durante un hueco: el stop se mantiene y se aplica en la primera vela
  válida (motor, AC-017-6); el trailing no se actualiza hasta que ATR14 exista en el tramo.
- Máximo 8 entradas EJECUTADAS por mes natural UTC, fechadas por el open_time de la vela de
  entrada, derivadas de las velas visibles; una posición a la vez (motor).
- Solo H4 (sin D1/H1).

Ubicación: `research/` porque la estrategia es RESEARCH (no elegible en Paper/Live) y se apoya
en `research.indicators` y `research.backtest`; `engines/strategy.py` es solo el motor y no
contiene estrategias.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from swingpilot.engines.strategy import EntryEvaluation, EntryProposal, StopProposal

from .backtest import SLIPPAGE, BacktestResult, EntrySignal, ExecutionModel, Trade, run_backtest
from .indicators import adx, atr

H4_MS = 4 * 3600 * 1000
MAX_ENTRIES_PER_MONTH = 8
_PARAMS = {"A": (25, 2.0), "B": (20, 2.0), "C": (25, 1.5), "D": (25, 3.0)}   # DEC-031 §1 / §0


def build_config(config_id: str) -> dict:
    """Contenido de configuración congelable (preregistro §6). Sin hashes."""
    thr, k = _PARAMS[config_id]
    return {"config_id": config_id,
            "entry": {"adx_comparison": "gt", "adx_period": 14, "adx_threshold": thr, "ema_period": 200,
                      "fill": "next_bar_open"},
            "exit": {"atr_multiplier": k, "atr_period": 14, "signal_reversal_exit": False,
                     "stop": "trailing_ratchet_close"},
            "signal_timeframe": "H4", "strategy_family": "TREND_FOLLOWING", "warmup_bars": 200}


def validate_config(cfg: dict) -> tuple[float, float]:
    """Fail-closed: el contenido debe ser exactamente el de §6 para A–D. Devuelve (umbral, k)."""
    cid = cfg.get("config_id") if isinstance(cfg, dict) else None
    if cid not in _PARAMS or cfg != build_config(cid):
        raise ValueError("configuración TF H4 no conforme al esquema §6 (A–D)")
    return float(cfg["entry"]["adx_threshold"]), float(cfg["exit"]["atr_multiplier"])


def _segment_start(o, h, lo, c, i: int) -> int:
    """Primer índice del tramo contiguo de velas válidas que termina en i."""
    j = i
    while j > 0 and not any(math.isnan(x[j - 1]) for x in (o, h, lo, c)):
        j -= 1
    return j


def ema_sma_seed(close: pd.Series, n: int = 200) -> float:
    """Último valor de la EMA de periodo n (α = 2/(n+1)) sembrada con la media simple de las n
    primeras velas del tramo (DEC-031 §1, P04). `indicators.ema` (pandas `adjust=False`) siembra con
    el primer valor; tras 200 velas esa semilla aún pesa ~13.7 %, por eso no se usa aquí. El tramo
    no contiene NaN por construcción. Menos de n velas → NaN."""
    x = close.to_numpy(dtype=float)
    if len(x) < n:
        return float("nan")
    s = pd.Series(x[n - 1:].copy())
    s.iloc[0] = x[:n].mean()
    return float(s.ewm(alpha=2.0 / (n + 1), adjust=False).mean().iloc[-1])


def _indicators(seg: pd.DataFrame):
    h, lo, c = seg["high"], seg["low"], seg["close"]
    return ema_sma_seed(c, 200), adx(h, lo, c, 14).iloc[-1], atr(h, lo, c, 14).iloc[-1]


def _month(ms: int) -> tuple[int, int]:
    d = datetime.fromtimestamp(ms / 1000, tz=timezone.utc)
    return d.year, d.month


class TrendFollowingH4Logic:
    """StrategyLogic para `research.backtest.run_backtest`. Solo ve `bars[: i + 1]`.
    Estado por ejecución (señales del límite mensual): se reinicia al empezar una serie nueva
    (índice que no avanza o primera vela distinta), QA FEAT-020 O1."""

    def __init__(self, config: dict, *, slippage: float = SLIPPAGE):
        self.adx_threshold, self.k = validate_config(config)
        self.warmup = config["warmup_bars"]
        self.slippage = slippage
        self._signals: list[tuple[int, float]] = []   # (índice de señal, distancia de stop)
        self._last_i = -1
        self._first_time = None

    def _sync(self, bars: pd.DataFrame, i: int) -> None:
        first = int(bars["open_time"].iloc[0])
        if i <= self._last_i or first != self._first_time:   # nueva ejecución o serie distinta
            self._signals.clear()
        self._last_i, self._first_time = i, first

    def _segment(self, bars: pd.DataFrame, i: int) -> pd.DataFrame:
        cols = [bars[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close")]
        return bars.iloc[_segment_start(*cols, i): i + 1]

    def _executed_in_month(self, bars: pd.DataFrame, i: int, month) -> int:
        n = 0
        for j, d in self._signals:
            if j + 1 > i:
                continue
            r = bars.iloc[j + 1]
            if any(math.isnan(r[k]) for k in ("open", "high", "low", "close")):
                continue
            stop, fill = r["open"] - d, r["open"] * (1 + self.slippage)
            if 0 < stop < fill and _month(int(r["open_time"])) == month:
                n += 1
        return n

    def entry_signal(self, bars: pd.DataFrame, i: int) -> EntrySignal | None:
        self._sync(bars, i)
        seg = self._segment(bars, i)
        if len(seg) < self.warmup:
            return None
        e, a, t = _indicators(seg)
        c = bars["close"].iloc[i]
        if not (np.isfinite(e) and np.isfinite(a) and np.isfinite(t) and t > 0):
            return None
        if not (c > e and a > self.adx_threshold):
            return None
        month = _month(int(bars["open_time"].iloc[i]) + H4_MS)
        if self._executed_in_month(bars, i, month) >= MAX_ENTRIES_PER_MONTH:
            return None
        d = self.k * float(t)
        self._signals.append((i, d))
        return EntrySignal(None, stop_distance=d)

    def exit_signal(self, bars, i, position) -> bool:
        return False                    # sin salida por inversión de señal

    def trailing_stop(self, bars: pd.DataFrame, i: int, position) -> float | None:
        self._sync(bars, i)
        seg = self._segment(bars, i)
        t = atr(seg["high"], seg["low"], seg["close"], 14).iloc[-1]
        if not np.isfinite(t):
            return None                 # sin ATR14 en el tramo: se mantiene el stop
        return max(position.stop, float(bars["close"].iloc[i]) - self.k * float(t))


def gap_affected(trade: Trade, bars: pd.DataFrame) -> bool:
    """DEC-031 anexo p.4: alguna vela NaN en (entry_time, exit_time]."""
    t = bars["open_time"]
    w = bars[(t > trade.entry_time) & (t <= trade.exit_time)]
    return bool(w[["open", "high", "low", "close"]].isna().any(axis=None))


def run_tf_h4(bars: pd.DataFrame, config: dict, model: ExecutionModel = ExecutionModel()
              ) -> tuple[BacktestResult, list[bool]]:
    """Backtest clásico del piloto; devuelve el resultado y `gap_affected` por operación.
    Fail-closed (QA FEAT-020 O2): exige rejilla H4 regular (huecos como filas NaN explícitas), que
    es lo que suponen el límite mensual y la regla de tramos."""
    t = bars["open_time"].to_numpy()
    if len(t) > 1 and not (np.diff(t) == H4_MS).all():
        raise ValueError("rejilla H4 irregular: los huecos deben ser filas NaN explícitas (DEC-029)")
    res = run_backtest(bars, TrendFollowingH4Logic(config, slippage=model.slippage), model)
    return res, [gap_affected(tr, bars) for tr in res.trades]


class TrendFollowingH4Strategy:
    """StrategyDefinition (engines/strategy.py). RESEARCH: excluida de Paper/Live por el motor."""
    family, status, experiment_ref, signal_timeframe, required_regimes = \
        "TREND_FOLLOWING", "RESEARCH", None, "H4", None
    version = "0.1.0"

    def __init__(self, config: dict):
        self.adx_threshold, self.k = validate_config(config)
        self.config = config
        self.strategy_id = f"TF_H4_{config['config_id']}"

    def _frame(self, market) -> pd.DataFrame:
        b = market.bars("H4")
        df = pd.DataFrame({"open_time": [x.open_time for x in b], "open": [x.open for x in b],
                           "high": [x.high for x in b], "low": [x.low for x in b], "close": [x.close for x in b]})
        gaps = df["open_time"].diff().fillna(H4_MS) != H4_MS     # tramo contiguo (velas ausentes = hueco)
        start = int(np.flatnonzero(gaps)[-1]) if gaps.any() else 0
        return df.iloc[start:].reset_index(drop=True)

    def evaluate_entry(self, market, regime, ml) -> EntryEvaluation:
        df = self._frame(market)
        if len(df) < self.config["warmup_bars"]:
            return EntryEvaluation(None, [f"calentamiento: {len(df)} < {self.config['warmup_bars']} velas H4"])
        e, a, t = _indicators(df)
        c = float(df["close"].iloc[-1])
        cond = [{"condition_id": "close_gt_ema200", "description": "close > EMA200", "timeframe": "H4",
                 "observed_value": c, "threshold": float(e), "operator": ">", "satisfied": bool(c > e)},
                {"condition_id": "adx14_gt_threshold", "description": "ADX14 > umbral", "timeframe": "H4",
                 "observed_value": float(a), "threshold": self.adx_threshold, "operator": ">",
                 "satisfied": bool(a > self.adx_threshold)}]
        failed = [x["condition_id"] for x in cond if not x["satisfied"]]
        if failed or not (np.isfinite(t) and t > 0):
            return EntryEvaluation(None, failed or ["atr14 no disponible"])
        d = self.k * float(t)
        return EntryEvaluation(EntryProposal(
            conditions=cond, entry_zone={"min": c, "max": c}, entry_reference_price=c,
            stop_loss={"price": c - d, "method": "ATR_DISTANCE_FROM_ENTRY_OPEN",
                       "parameters": {"atr_period": 14, "atr_multiplier": self.k, "distance": d}},
            exit_mechanism={"type": "STOP_LOSS", "trigger_condition": "precio ≤ stop trailing",
                            "execution_method": "stop en Binance", "failure_procedure": "cierre protector"},
            invalidation_conditions=["stop tocado"]))

    def evaluate_exit(self, market, position):
        return None

    def trailing_stop(self, market, position) -> StopProposal | None:
        df = self._frame(market)
        t = atr(df["high"], df["low"], df["close"], 14).iloc[-1]
        if not np.isfinite(t):
            return None
        new = float(df["close"].iloc[-1]) - self.k * float(t)
        if not new > position.current_stop:
            return None
        return StopProposal(new, "TRAILING_RATCHET_CLOSE", {"atr_period": 14, "atr_multiplier": self.k})
