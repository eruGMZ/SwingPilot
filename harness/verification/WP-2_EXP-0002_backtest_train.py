"""WP-2 (DEC-033): backtest de Train del piloto TF H4 EXP-0002, métricas de DEC-030 A e informe P6.

Reproducción documentada (sin escrituras en el registro):
    .venv/bin/python harness/verification/WP-2_EXP-0002_backtest_train.py --metrics-only
  Comprueba que constan, una sola vez y certificados, CONFIGURATION_EVALUATED/EVALUATION_PERSISTED de A–D ligados
  al SHA del preregistro; que contenido, execution_model y costs usados coinciden con los congelados (O3/O4, sin
  escribir); recalcula las operaciones y regenera WP-2_EXP-0002_resultados.json completo; verifica que el SHA-256
  del registro no cambia. El cargador de desarrollo sí anota cada lectura en var/access_logs/EXP-0002_WP-2.jsonl
  (auditoría de accesos, fuera de Git, no es el registro de experimentos).
`--evaluate` (ejecución original de 2026-12-03, ya hecha): transiciones no terminales e inicio de evaluación por la
ruta O3/O4. Se niega si ya consta alguna evaluación de EXP-0002 (append-only; no se reevalúa).
Solo Train: el cargador de desarrollo trunca a cuts_ms.train_end para TRADE_RATE_PILOT. Sin WF ni estado terminal.
"""
import hashlib
import json
import math
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "src"))

from swingpilot.research import acceptance as AC  # noqa: E402
from swingpilot.research.backtest import ExecutionModel  # noqa: E402
from swingpilot.research.experiments import ExperimentRegistry  # noqa: E402
from swingpilot.research.partitions import PartitionLoader  # noqa: E402
from swingpilot.research.preregistration import FrozenPreregistration  # noqa: E402
from swingpilot.research.prereg_store import DEFAULT_ROOT, PreregistrationStore  # noqa: E402
from swingpilot.research.snapshot import load_manifest_with_sha, verify_snapshot  # noqa: E402
from swingpilot.research.preregistration import canonical_json, evaluation_evidence_error  # noqa: E402
from swingpilot.research.tf_h4 import H4_MS, TrendFollowingH4Logic, _segment_start, gap_affected, run_tf_h4  # noqa: E402

EID, ACTOR, PLANNED = "EXP-0002", "orquestador", ["A", "B", "C", "D"]
SHA = "20e6be1881ec7372b285e4f4c38364aad928045bb67e2bbc73d83f5b70daee9c"
MANIFEST = REPO / "research" / "snapshots" / "SNAP-0001.json"
DATA_ROOT = REPO / "var" / "snapshots"
REGISTRY = REPO / "research" / "experiments" / "registry.jsonl"
ACCESS_LOG = REPO / "var" / "access_logs" / "EXP-0002_WP-2.jsonl"
OUT = REPO / "harness" / "verification" / "WP-2_EXP-0002_resultados.json"
MONTH_MS = 30.436875 * 86_400_000
TWO_MONTHS_MS = 2 * MONTH_MS
RISK = 0.015
N_BOOT, SEED, BLOCK = 10000, 20261202, 3


# --- estadística (sin scipy) -------------------------------------------------------------------
def _pois_cdf(k: int, mu: float) -> float:
    """CDF de Poisson en espacio logarítmico (exp(-mu) subdesborda para mu > ~745)."""
    if k < 0:
        return 0.0
    if mu <= 0:
        return 1.0
    logs = [i * math.log(mu) - mu - math.lgamma(i + 1) for i in range(k + 1)]
    m = max(logs)
    return min(math.exp(m) * sum(math.exp(x - m) for x in logs), 1.0)


def _bisect(f, lo, hi, it=200):
    for _ in range(it):
        mid = (lo + hi) / 2
        if f(mid):
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


def garwood(n: int, alpha: float = 0.05) -> tuple[float, float]:
    """IC exacto de Poisson para la media de conteos (Garwood 1936), por inversión de la CDF."""
    hi_bound = n + 20 * math.sqrt(n + 1) + 20
    lower = 0.0 if n == 0 else _bisect(lambda mu: 1 - _pois_cdf(n - 1, mu) >= alpha / 2, 0.0, hi_bound)
    upper = _bisect(lambda mu: _pois_cdf(n, mu) <= alpha / 2, 0.0, hi_bound)
    return lower, upper


def block_bootstrap_rate(counts: list[int]) -> tuple[float, float]:
    """Bootstrap por bloques móviles sobre meses: IC percentil 95% de la tasa mensual media."""
    x = np.asarray(counts, dtype=float)
    m = len(x)
    rng = np.random.default_rng(SEED)
    starts = np.arange(m - BLOCK + 1)
    nb = math.ceil(m / BLOCK)
    means = np.empty(N_BOOT)
    for b in range(N_BOOT):
        idx = np.concatenate([np.arange(s, s + BLOCK) for s in rng.choice(starts, nb)])[:m]
        means[b] = x[idx].mean()
    return float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))


def _utc(ms) -> datetime:
    return datetime.fromtimestamp(int(ms) / 1000, tz=timezone.utc)


def _iso(ms) -> str:
    return _utc(ms).strftime("%Y-%m-%dT%H:%M:%SZ")


def _num(x):
    return None if x is None or (isinstance(x, float) and not math.isfinite(x)) else x


# --- P6 -------------------------------------------------------------------------------------------
def nan_runs(bars: pd.DataFrame) -> list[tuple[int, int]]:
    """(primer índice NaN, último índice NaN) de cada hueco."""
    bad = bars[["open", "high", "low", "close"]].isna().any(axis=1).to_numpy()
    runs, i = [], 0
    while i < len(bad):
        if bad[i]:
            j = i
            while j + 1 < len(bad) and bad[j + 1]:
                j += 1
            runs.append((i, j))
            i = j + 1
        else:
            i += 1
    return runs


def stop_before(bars, cfg, trade, upto: int) -> float:
    """Stop vigente al abrir la vela `upto`, reconstruido con la misma lógica (trailing solo sube)."""
    logic = TrendFollowingH4Logic(cfg)
    t = bars["open_time"].to_numpy()
    ent = int(np.searchsorted(t, trade.entry_time))
    stop = trade.initial_stop
    for i in range(ent, upto):
        r = bars.iloc[i]
        if any(math.isnan(r[k]) for k in ("open", "high", "low", "close")):
            continue
        new = logic.trailing_stop(bars.iloc[: i + 1], i, SimpleNamespace(stop=stop))
        if new is not None and math.isfinite(new) and new > stop:
            stop = new
    return stop


def r_at(trade, ref_exit: float, model: ExecutionModel) -> float:
    """R neto si la salida se ejecutara a `ref_exit` (mismas fricciones que el motor)."""
    s, fee = model.slippage, model.commission_rate
    entry_ref = trade.entry_price / (1 + s)
    risk = trade.entry_price - trade.initial_stop
    fill = ref_exit * (1 - s)
    gross = (ref_exit - entry_ref) / risk
    slip = ((trade.entry_price - entry_ref) + (ref_exit - fill)) / risk
    comm = fee * (trade.entry_price + fill) / risk
    return gross - slip - comm


def p6_report(bars, cfg, trades, flags, runs, model, months):
    t = bars["open_time"].to_numpy()
    open_nan = 0
    affected_detail = []
    for tr, f in zip(trades, flags):
        w = (t > tr.entry_time) & (t <= tr.exit_time)
        n = int(bars.loc[w, ["open", "high", "low", "close"]].isna().any(axis=1).sum())
        open_nan += n
        if not f:
            continue
        gaps = []
        for a, b in runs:
            if not (tr.entry_time < t[a] <= tr.exit_time):
                continue
            nxt = b + 1
            if nxt >= len(bars):
                continue
            s_v = stop_before(bars, cfg, tr, nxt)
            o = float(bars["open"].iloc[nxt])
            gaps.append({"gap_start": _iso(t[a]), "nan_slots": b - a + 1, "next_valid_open_time": _iso(t[nxt]),
                         "stop_vigente": s_v, "next_valid_open": o,
                         "r_if_exit_at_stop": r_at(tr, s_v, model), "r_if_exit_at_next_open": r_at(tr, o, model),
                         "stop_touched_on_next_valid": bool(o <= s_v or float(bars["low"].iloc[nxt]) <= s_v)})
        affected_detail.append({"entry_time": _iso(tr.entry_time), "exit_time": _iso(tr.exit_time),
                                "exit_reason": tr.exit_reason, "net_r": tr.net_r, "gaps": gaps})
    all_r = [x.net_r for x in trades]
    clean = [x.net_r for x, f in zip(trades, flags) if not f]
    aff = [x.net_r for x, f in zip(trades, flags) if f]
    abs_total = sum(abs(x) for x in all_r) or float("nan")
    # reinicios de calentamiento: huecos que caen sin posición abierta después de la primera vela operable
    in_pos = np.zeros(len(bars), dtype=bool)
    for tr in trades:
        in_pos |= (t > tr.entry_time) & (t <= tr.exit_time)
    warm_resets = sum(1 for a, _ in runs if not in_pos[a])
    stop_suspensions = sum(1 for a, _ in runs if in_pos[a])
    return {"nan_slots_total_train": int(sum(b - a + 1 for a, b in runs)), "nan_runs_train": len(runs),
            "nan_slots_overlapping_open_positions": open_nan,
            "gap_affected_trades": len(aff), "gap_affected_pct_trades": 100 * len(aff) / len(trades) if trades else None,
            "gap_affected_net_r": sum(aff), "gap_affected_pct_abs_r": 100 * sum(abs(x) for x in aff) / abs_total,
            "gap_affected_pct_net_r": 100 * sum(aff) / sum(all_r) if sum(all_r) else None,
            "with_gap_affected": {"trades": len(all_r), "r": len(all_r) / months, "pf": _num(AC.profit_factor(all_r)),
                                  "expectancy_r": _num(AC.expectancy(all_r))},
            "without_gap_affected": {"trades": len(clean), "r": len(clean) / months,
                                     "pf": _num(AC.profit_factor(clean)), "expectancy_r": _num(AC.expectancy(clean))},
            "affected_trade_exit_ranges": affected_detail,
            "warmup_restarts_by_gaps": warm_resets,
            "gaps_during_open_position_trailing_segment_restarts": stop_suspensions}


# --- principal ------------------------------------------------------------------------------------
def _sha_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def effective_start_index(bars: pd.DataFrame, warmup: int) -> int:
    """Primer índice i cuyo tramo contiguo de velas válidas (tf_h4._segment_start, P18) tiene ≥ `warmup`
    velas: la primera señal posible es al cierre de i y la primera entrada a la apertura de i + 1."""
    cols = [bars[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close")]
    for i in range(len(bars)):
        if any(math.isnan(x[i]) for x in cols):
            continue
        if i - _segment_start(*cols, i) + 1 >= warmup:
            return i
    raise RuntimeError("ningún tramo alcanza el calentamiento")


def _evaluate(reg, fz, content, manifest, msha):
    """Modo --evaluate (histórico). Append-only: nunca reevalúa."""
    if any(r.get("experiment_id") == EID and r.get("kind") == "CONFIGURATION_EVALUATED" for r in reg.records()):
        raise SystemExit("ya constan evaluaciones de EXP-0002: --evaluate rechazado (append-only); use --metrics-only")
    st = reg.state(EID)
    if st == "PREREGISTERED":
        reg.transition(EID, "DATA_VALIDATION", actor=ACTOR, reason="DEC-033 WP-2")
        st = reg.state(EID)
    if st == "DATA_VALIDATION":
        reg.transition(EID, "DEVELOPMENT", actor=ACTOR, reason="DEC-033 WP-2",
                       evidence={"snapshot_verified": {"snapshot_id": manifest["snapshot_id"], "manifest_sha256": msha,
                                                       "train_val_sha256": manifest["files"]["train_val"]["sha256"]}})
    for c in PLANNED:
        fz.begin_evaluation(c, registry=reg, config_content=content["model_config"]["configurations"][c],
                            execution_model=content["execution_model"], costs=content["costs"], actor=ACTOR)


def _existing_evaluations(reg, fz, content) -> dict:
    """Modo --metrics-only: evidencia ya persistida de A–D, validada sin escribir."""
    recs = reg.records()
    lines = REGISTRY.read_bytes().splitlines()
    out = {}
    if reg.state(EID) not in ("DEVELOPMENT", "REJECTED"):  # REJECTED: estado terminal aplicado por DEC-034
        raise AssertionError(reg.state(EID))
    for c in PLANNED:
        idx = [i for i, r in enumerate(recs) if r.get("kind") == "CONFIGURATION_EVALUATED"
               and r.get("experiment_id") == EID and r.get("config_id") == c]
        if not (len(idx) == 1):
            raise AssertionError(f"{c}: se esperaba exactamente un CONFIGURATION_EVALUATED, hay {len(idx)}")
        ev = recs[idx[0]]
        if not (ev["preregistration_sha256"] == SHA and ev["partition"] == "train_val"):
            raise AssertionError(ev)
        line_sha = hashlib.sha256(lines[idx[0]]).hexdigest()
        markers = [r for r in recs if r.get("kind") == "EVALUATION_PERSISTED" and r.get("experiment_id") == EID
                   and r.get("config_id") == c]
        if not (any(x["line_sha256"] == line_sha for m in markers for x in m["certifies"])):
            raise AssertionError(f"{c}: sin certificado")
        why = evaluation_evidence_error(reg, EID, c)
        if not (why is None):
            raise AssertionError(why)
        cfg = content["model_config"]["configurations"][c]
        if not (hashlib.sha256(canonical_json(cfg).encode("utf-8")).hexdigest() == content["model_config"]["config_sha256"][c]):
            raise AssertionError(f"{c}: config_sha256 no coincide")
        why = fz._usage_binding_error(c, reg, cfg, content["execution_model"], content["costs"])   # O3/O4, sin E/S
        if not (why is None):
            raise AssertionError(f"{c}: {why}")
        out[c] = {"configuration_evaluated": ev, "line_sha256": line_sha,
                  "evaluation_persisted_marker_ids": [m["marker_id"] for m in markers],
                  "config_sha256": content["model_config"]["config_sha256"][c], "binding_o3_o4": "OK"}
    return out


def main():
    metrics_only = "--metrics-only" in sys.argv
    if metrics_only == ("--evaluate" in sys.argv):
        raise SystemExit("uso: --metrics-only (reproducción documentada) | --evaluate (histórico, append-only)")
    reg_sha_before = _sha_file(REGISTRY)
    print("verify_snapshot:", verify_snapshot(MANIFEST, DATA_ROOT))
    manifest, msha = load_manifest_with_sha(MANIFEST)
    store = PreregistrationStore(DEFAULT_ROOT)
    content = store.verify_cited(EID, SHA)
    fz = FrozenPreregistration(content, SHA, "stored")
    fz.verify()
    model = ExecutionModel(**content["execution_model"])
    reg = ExperimentRegistry(REGISTRY)
    if not metrics_only:
        _evaluate(reg, fz, content, manifest, msha)
    evaluations = _existing_evaluations(reg, fz, content)

    loader = PartitionLoader(MANIFEST, DATA_ROOT, ACCESS_LOG, registry=reg, prereg_store=store)
    train_end = manifest["cuts_ms"]["train_end"]
    out = {"experiment_id": EID, "preregistration_sha256": SHA, "decision": "DEC-033",
           "mode": "metrics-only" if metrics_only else "evaluate",
           "train_end_exclusive": _iso(train_end), "execution_model": content["execution_model"],
           "costs": content["costs"], "evaluations": evaluations, "configs": {}}
    results = {}
    for c in PLANNED:
        cfg = content["model_config"]["configurations"][c]
        bars = loader.load_train_val_for_configuration(EID, c, interval="4h")
        bars = bars[["open_time", "open", "high", "low", "close"]].sort_values("open_time").reset_index(drop=True)
        if not (int(bars["open_time"].max()) < train_end):
            raise AssertionError("dato fuera de Train")
        res, flags = run_tf_h4(bars, cfg, model)
        results[c] = (bars, cfg, res, flags)

    bars0 = results["A"][0]
    for c in PLANNED:
        if not (results[c][0].equals(bars0)):
            raise AssertionError('comprobación fallida')
    warmup = content["model_config"]["configurations"]["A"]["warmup_bars"]
    i0 = effective_start_index(bars0, warmup)
    eff_start, eff_end = int(bars0["open_time"].iloc[i0 + 1]), train_end
    for c in PLANNED:
        if not (all(tr.entry_time >= eff_start for tr in results[c][2].trades)):
            raise AssertionError(f"{c}: entrada antes del calentamiento")
    months = (eff_end - eff_start) / MONTH_MS
    m0 = _utc(eff_start)
    cal = pd.period_range(f"{m0.year}-{m0.month:02d}", _utc(eff_end - 1).strftime("%Y-%m"), freq="M")
    valid = ~bars0[["open", "high", "low", "close"]].isna().any(axis=1).to_numpy()
    out["window"] = {"train_first_bar": _iso(bars0["open_time"].iloc[0]),
                     "warmup_rule": f"{warmup} velas H4 válidas CONSECUTIVAS (P18; tf_h4._segment_start)",
                     "warmup_complete_bar": _iso(bars0["open_time"].iloc[i0]), "effective_start": _iso(eff_start),
                     "end_exclusive": _iso(eff_end), "effective_months": months, "calendar_months": len(cal),
                     "bars": len(bars0), "nan_bars": int((~valid).sum())}
    runs = nan_runs(bars0)

    r_A, total = None, 0
    for c in PLANNED:
        bars, cfg, res, flags = results[c]
        trades = res.trades
        n = len(trades)
        total += n
        r = n / months
        lo, hi = garwood(n)
        mc = Counter(pd.Period(_utc(tr.entry_time).strftime("%Y-%m"), "M") for tr in trades)
        counts = [mc.get(p, 0) for p in cal]
        mean = float(np.mean(counts))
        disp = float(np.var(counts, ddof=1) / mean) if mean > 0 else None
        by_year = {}
        for y in sorted({p.year for p in cal}):
            ys = max(eff_start, int(datetime(y, 1, 1, tzinfo=timezone.utc).timestamp() * 1000))
            ye = min(eff_end, int(datetime(y + 1, 1, 1, tzinfo=timezone.utc).timestamp() * 1000))
            ny = sum(1 for tr in trades if ys <= tr.entry_time < ye)
            by_year[str(y)] = {"trades": ny, "months": (ye - ys) / MONTH_MS, "r": ny / ((ye - ys) / MONTH_MS)}
        if c == "A":
            r_A = r
        net = [tr.net_r for tr in trades]
        eq = res.equity_curve(RISK, 10_000.0)
        rets = [RISK * x for x in net]
        sd = float(np.std(rets, ddof=1)) if n > 1 else float("nan")
        hold_days = sorted((tr.exit_time - tr.entry_time) / 86_400_000 for tr in trades)
        entry = {"strategy_id": f"TF_H4_{c}", "trades": n, "r": r, "r_ci95_garwood": [lo / months, hi / months],
                 "monthly_counts_dispersion_index": disp, "r_by_year": by_year,
                 "trade_count_by_exit_reason": dict(Counter(tr.exit_reason for tr in trades)),
                 "skipped_signals": res.skipped_signals, "invalid_signals": res.invalid_signals,
                 "gap_affected_count": int(sum(flags)),
                 "profit_factor": _num(AC.profit_factor(net)), "expectancy_r": _num(AC.expectancy(net)),
                 "net_r_total": float(sum(net)), "max_drawdown": AC.max_drawdown(eq), "final_equity_usdt": eq[-1],
                 "sharpe_per_trade_mean_over_sd": _num(float(np.mean(rets)) / sd) if n > 1 and sd > 0 else None,
                 "holding_days": {"min": hold_days[0], "p25": float(np.percentile(hold_days, 25)),
                                  "median": float(np.median(hold_days)), "p75": float(np.percentile(hold_days, 75)),
                                  "max": hold_days[-1]} if n else None,
                 "trades_held_over_2_months": sum(1 for tr in trades if tr.exit_time - tr.entry_time > TWO_MONTHS_MS),
                 "min_trades_A_rule_30": (n >= 30) if c == "A" else None}
        if disp is not None and disp > 1.5:
            blo, bhi = block_bootstrap_rate(counts)
            entry["r_ci95_moving_block_bootstrap"] = [blo, bhi]
            entry["bootstrap"] = {"n_resamples": N_BOOT, "seed": SEED, "block_size": BLOCK, "unit": "calendar month"}
        entry["p6"] = p6_report(bars, cfg, trades, flags, runs, model, months)
        entry["trades_detail"] = [{"entry_time": _iso(tr.entry_time), "exit_time": _iso(tr.exit_time),
                                   "entry_price": tr.entry_price, "exit_price": tr.exit_price,
                                   "initial_stop": tr.initial_stop, "exit_reason": tr.exit_reason,
                                   "net_r": tr.net_r, "gap_affected": bool(f)} for tr, f in zip(trades, flags)]
        out["configs"][c] = entry

    ppy = 12 * r_A
    for c in PLANNED:
        s = out["configs"][c]["sharpe_per_trade_mean_over_sd"]
        out["configs"][c]["sharpe_annualized_12rA"] = s * math.sqrt(ppy) if s is not None else None
    out["sharpe_periods_per_year"] = ppy
    lo, hi = garwood(total)
    out["aggregate"] = {"trades": total, "config_months": 4 * months, "r_per_config": total / (4 * months),
                        "r_ci95_garwood_per_config": [lo / (4 * months), hi / (4 * months)],
                        "viability_indicator_r_ge_0_91": {c: out["configs"][c]["r"] >= 0.91 for c in PLANNED}}
    # Línea base: TODO el Train («mismo Train», statistical_tests.naive_baseline), neta de un viaje de ida y vuelta
    s, fee = model.slippage, model.commission_rate
    w = bars0.dropna(subset=["open", "high", "low", "close"])
    o, cl = float(w["open"].iloc[0]), float(w["close"].iloc[-1])
    out["baseline_buy_and_hold"] = {"window": "Train completo de SNAP-0001",
                                    "from_open_of": _iso(w["open_time"].iloc[0]),
                                    "to_close_of": _iso(w["open_time"].iloc[-1]),
                                    "open": o, "close": cl, "gross_return": cl / o - 1,
                                    "net_return": (cl * (1 - s) * (1 - fee)) / (o * (1 + s) * (1 + fee)) - 1,
                                    "role": "informativa"}
    out["state_after"] = reg.state(EID)
    reg_sha_after = _sha_file(REGISTRY)
    out["registry_sha256"] = {"before": reg_sha_before, "after": reg_sha_after}
    if metrics_only and reg_sha_after != reg_sha_before:
        raise SystemExit("el registro cambió en modo --metrics-only")
    OUT.write_text(json.dumps(out, indent=1, ensure_ascii=False, default=str) + "\n")
    print("written", OUT, "registry", reg_sha_before, "->", reg_sha_after)


if __name__ == "__main__":
    main()
