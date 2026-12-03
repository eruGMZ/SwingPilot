"""Velas de SNAP-0001, SOLO Train, para el ciclo E1..E9 (QA de cierre §3 d.4; DEC-035 paso 3).

Acceso: el único cargador público de desarrollo, `PartitionLoader.load_train_val_for_configuration`, con el par
ya registrado y certificado EXP-0002/A (piloto de tasa: el cargador recorta a `cuts_ms.train_end`, sin
Validation). No escribe en el registro de experimentos; anota cada lectura en el registro de accesos indicado.
Se comprueba además `open_time < train_end` en cada temporalidad.
"""
import math
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
import sys  # noqa: E402

sys.path.insert(0, str(ROOT / "src"))

from swingpilot.engines.common import MarketInput  # noqa: E402
from swingpilot.market_data.candles import Candle, interval_ms  # noqa: E402
from swingpilot.research.experiments import ExperimentRegistry  # noqa: E402
from swingpilot.research.partitions import PartitionLoader  # noqa: E402
from swingpilot.research.prereg_store import DEFAULT_ROOT, PreregistrationStore  # noqa: E402
from swingpilot.research.snapshot import load_manifest_with_sha  # noqa: E402

MANIFEST = ROOT / "research" / "snapshots" / "SNAP-0001.json"
DATA_ROOT = ROOT / "var" / "snapshots"
REGISTRY = ROOT / "research" / "experiments" / "registry.jsonl"
ACCESS_EID, ACCESS_CONFIG = "EXP-0002", "A"
TFS = {"D1": "1d", "H4": "4h", "H1": "1h"}


def available() -> bool:
    return (DATA_ROOT / "SNAP-0001").is_dir() and MANIFEST.is_file() and REGISTRY.is_file()


def load_train(access_log: Path) -> tuple[dict[str, pd.DataFrame], str, int]:
    """(velas por temporalidad, SHA-256 del manifiesto, train_end en ms). Solo Train."""
    manifest, sha = load_manifest_with_sha(MANIFEST)
    train_end = manifest["cuts_ms"]["train_end"]
    loader = PartitionLoader(MANIFEST, DATA_ROOT, access_log, registry=ExperimentRegistry(REGISTRY),
                             prereg_store=PreregistrationStore(DEFAULT_ROOT))
    frames = {}
    for tf, iv in TFS.items():
        df = loader.load_train_val_for_configuration(ACCESS_EID, ACCESS_CONFIG, interval=iv)
        df = df.sort_values("open_time").reset_index(drop=True)
        if len(df) and int(df["open_time"].max()) >= train_end:
            raise AssertionError(f"{tf}: vela fuera de Train")
        frames[tf] = df
    return frames, sha, train_end


def market_at(frames: dict[str, pd.DataFrame], server_time_ms: int, n: int, manifest_sha: str) -> MarketInput | None:
    """Últimas `n` velas CERRADAS antes de `server_time_ms` por temporalidad, contiguas y sin NaN; None si no hay."""
    candles = {}
    for tf, iv in TFS.items():
        df = frames[tf]
        w = df[df["close_time"] < server_time_ms].tail(n)
        if len(w) < n or w[["open", "high", "low", "close", "volume"]].isna().any(axis=None):
            return None
        if len(w) > 1 and not (w["open_time"].diff().iloc[1:] == interval_ms(iv)).all():
            return None
        candles[tf] = [Candle(iv, int(r.open_time), int(r.close_time), float(r.open), float(r.high), float(r.low),
                              float(r.close), float(r.volume)) for r in w.itertuples()]
    mk = MarketInput(candles, source="snapshot", server_time_ms=server_time_ms, snapshot_id="SNAP-0001",
                     snapshot_manifest_sha256=manifest_sha)
    return mk if all(mk.has_last_closed(tf) and mk.inconsistency(tf) is None for tf in TFS) else None


def h4_closes(frames, train_end: int, start_ms: int):
    """Instantes de servidor = cierre de cada vela H4 de Train posterior a `start_ms` (orden creciente)."""
    t = frames["H4"]["open_time"]
    for ot in t[(t >= start_ms)].tolist():
        st = int(ot) + interval_ms("4h")
        if st <= train_end:
            yield st


def finite(x) -> bool:
    return isinstance(x, float) and math.isfinite(x)
