"""D4-INTEGRITY-HARDENING (DEC-026 §B; L1–L3 de D4-FINITE-QA).

L1: hash y parseo de train_val sobre los mismos bytes (una sola lectura). L3: integridad de filas en el
cargador de particiones. Sin red; solo snapshots sintéticas y archivos temporales.
"""
import builtins
import hashlib
import json
import os
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from swingpilot.research import partitions as PT  # noqa: E402
from swingpilot.research import snapshot as SN  # noqa: E402
from swingpilot.research.partitions import PartitionAccessError  # noqa: E402
from swingpilot.research.snapshot import SnapshotError, canonical_content_digest, verify_snapshot  # noqa: E402
from test_snapshot import _loader, build  # noqa: E402


def _root(tmp):
    return tmp / "var" / "snapshots"


def _rewrite(res, mutate, rebind=True):
    """Reescribe train_val.parquet (sintético) con `mutate(df)` y, si `rebind`, religa el hash del manifiesto."""
    path = res.data_dir / "train_val.parquet"
    df = SN.pq.read_table(path).to_pandas()
    mutate(df)
    os.chmod(path, 0o644)
    SN.pq.write_table(SN.pyarrow.Table.from_pandas(df, preserve_index=False), path)
    if rebind:
        m = json.loads(res.manifest_path.read_text())
        m["files"]["train_val"]["sha256"] = SN.sha256_file(path)
        res.manifest_path.write_text(json.dumps(m))
    return path


def _spy_open(monkeypatch, name="train_val.parquet"):
    opens = []
    real = builtins.open
    real_os_open = os.open

    def spy(file, *a, **k):
        if isinstance(file, (str, os.PathLike)) and Path(file).name == name:
            opens.append(str(file))
        return real(file, *a, **k)

    def os_spy(file, *a, **k):
        if isinstance(file, (str, os.PathLike)) and Path(file).name == name:
            opens.append(str(file))
        return real_os_open(file, *a, **k)

    monkeypatch.setattr(builtins, "open", spy)
    monkeypatch.setattr(os, "open", os_spy)
    return opens


def _forbid_parse(monkeypatch, mod):
    def boom(*a, **k):
        raise AssertionError("se parseó antes de verificar el hash")
    monkeypatch.setattr(mod.pq, "read_table", boom)
    monkeypatch.setattr(mod.pq, "ParquetFile", boom)


# --- L1: una sola lectura; hash y parseo sobre los mismos bytes ------------------------------------

@pytest.mark.parametrize("which", ["snapshot", "partition"])
def test_single_read_and_parse_uses_the_hashed_bytes(tmp_path, monkeypatch, which):
    res = build(tmp_path)
    seen = []
    real = SN.pq.read_table

    def spy(src, *a, **k):
        seen.append(src)
        return real(src, *a, **k)
    monkeypatch.setattr(SN.pq, "read_table", spy)
    monkeypatch.setattr(SN, "sha256_file", lambda *a: pytest.fail("verificación por segunda lectura"))
    opens = _spy_open(monkeypatch)
    if which == "snapshot":
        assert verify_snapshot(res.manifest_path, _root(tmp_path))["train_val"]
    else:
        assert len(_loader(res, tmp_path)._load_train_val_for_inspection()) > 0
    assert len(opens) == 1                                    # un único open() del archivo
    assert len(seen) == 1 and isinstance(seen[0], SN.pyarrow.BufferReader)   # se parsean bytes en memoria


def test_file_replaced_between_hash_and_parse_is_ignored_by_verify(tmp_path, monkeypatch):
    res = build(tmp_path)
    path = res.data_dir / "train_val.parquet"
    real = SN.pq.read_table

    def swap_then_parse(src, *a, **k):
        os.chmod(path, 0o644)
        path.write_bytes(b"PAR1 reemplazo hostil")           # reemplazo tras el hash, antes del parseo
        return real(src, *a, **k)
    monkeypatch.setattr(SN.pq, "read_table", swap_then_parse)
    assert verify_snapshot(res.manifest_path, _root(tmp_path))["train_val"] == \
        json.loads(res.manifest_path.read_text())["files"]["train_val"]["sha256"]


def test_file_replaced_between_hash_and_parse_is_ignored_by_partition(tmp_path, monkeypatch):
    res = build(tmp_path)
    path = res.data_dir / "train_val.parquet"
    expected = SN.pq.read_table(path).to_pandas()
    real = PT.pq.read_table

    def swap_then_parse(src, *a, **k):
        os.chmod(path, 0o644)
        path.write_bytes(b"PAR1 reemplazo hostil")
        return real(src, *a, **k)
    monkeypatch.setattr(PT.pq, "read_table", swap_then_parse)
    pd.testing.assert_frame_equal(_loader(res, tmp_path)._load_train_val_for_inspection(), expected)


def test_hash_mismatch_fails_before_parsing(tmp_path, monkeypatch):
    res = build(tmp_path)
    path = res.data_dir / "train_val.parquet"
    os.chmod(path, 0o644)
    with open(path, "ab") as fh:
        fh.write(b"x")
    loader = _loader(res, tmp_path)
    _forbid_parse(monkeypatch, SN)
    _forbid_parse(monkeypatch, PT)
    with pytest.raises(SnapshotError, match="SHA-256"):
        verify_snapshot(res.manifest_path, _root(tmp_path))
    with pytest.raises(PartitionAccessError, match="SHA-256"):
        loader._load_train_val_for_inspection()


# --- L3: integridad de filas en la carga de particiones -------------------------------------------

@pytest.mark.parametrize("mutation,match", [("inf", "infinito"), ("-inf", "infinito"), ("partial", "NaN parcial")])
def test_partition_rejects_non_finite_and_partial_nan_rows(tmp_path, mutation, match):
    res = build(tmp_path)

    def mut(df):
        if mutation == "partial":
            df.loc[10, "volume"] = float("nan")
        else:
            df.loc[10, "high"] = float(mutation)
    _rewrite(res, mut)
    with pytest.raises(SnapshotError, match=match):
        _loader(res, tmp_path)._load_train_val_for_inspection("1h")


def test_partition_accepts_explicit_gaps_and_digest_is_unchanged(tmp_path):
    res = build(tmp_path)
    df = _loader(res, tmp_path)._load_train_val_for_inspection()
    gaps = df[SN._OHLCV].isna().all(axis=1)
    assert gaps.any() and not df[SN._OHLCV][~gaps].isna().any().any()     # hay huecos de cinco NaN
    recorded = json.loads(res.manifest_path.read_text())["files"]["train_val"]["canonical_digest"]
    assert canonical_content_digest(df) == recorded                       # semántica de digest intacta


def test_partition_failure_is_fail_closed_and_does_not_modify_files(tmp_path):
    res = build(tmp_path)
    path = _rewrite(res, lambda df: df.__setitem__("volume", df["volume"].where(df.index != 3, float("nan"))))
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    with pytest.raises(SnapshotError):
        _loader(res, tmp_path)._load_train_val_for_inspection()
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before


# --- L2: symlinks (solo archivos temporales sintéticos) -------------------------------------------

def test_symlinked_train_val_to_foreign_content_is_rejected_by_hash(tmp_path, monkeypatch):
    res = build(tmp_path)
    path = res.data_dir / "train_val.parquet"
    decoy = tmp_path / "decoy.parquet"
    decoy.write_bytes(path.read_bytes() + b"x")
    path.unlink()
    path.symlink_to(decoy)
    _forbid_parse(monkeypatch, SN)
    with pytest.raises(SnapshotError, match="simbólico"):
        verify_snapshot(res.manifest_path, _root(tmp_path))


def test_symlinked_train_val_with_rebound_hash_still_fails_row_integrity(tmp_path):
    res = build(tmp_path)
    path = res.data_dir / "train_val.parquet"
    decoy = tmp_path / "decoy.parquet"
    df = SN.pq.read_table(path).to_pandas()
    df.loc[10, "high"] = float("inf")
    SN.pq.write_table(SN.pyarrow.Table.from_pandas(df, preserve_index=False), decoy)
    path.unlink()
    path.symlink_to(decoy)
    m = json.loads(res.manifest_path.read_text())
    m["files"]["train_val"]["sha256"] = SN.sha256_file(decoy)
    res.manifest_path.write_text(json.dumps(m))
    with pytest.raises(SnapshotError, match="simbólico"):
        verify_snapshot(res.manifest_path, _root(tmp_path))
    with pytest.raises(PartitionAccessError, match="simbólico"):
        _loader(res, tmp_path)._load_train_val_for_inspection()


def test_hardlinked_train_val_is_rejected(tmp_path):
    res = build(tmp_path)
    path = res.data_dir / "train_val.parquet"
    extra = tmp_path / "train_val-hardlink.parquet"
    os.link(path, extra)
    with pytest.raises(SnapshotError, match="hardlinks"):
        verify_snapshot(res.manifest_path, _root(tmp_path))
    extra.unlink()


def test_dangling_symlink_train_val_is_rejected(tmp_path):
    res = build(tmp_path)
    path = res.data_dir / "train_val.parquet"
    path.unlink()
    path.symlink_to(tmp_path / "missing-decoy.parquet")
    with pytest.raises(SnapshotError, match="archivo regular|archivo simbólico|ruta"):
        verify_snapshot(res.manifest_path, _root(tmp_path))


def test_symlinked_snapshot_directory_is_rejected(tmp_path):
    res = build(tmp_path)
    real_dir = res.data_dir
    redirected = tmp_path / "redirected-snapshot"
    real_dir.rename(redirected)
    real_dir.symlink_to(redirected, target_is_directory=True)
    with pytest.raises(SnapshotError, match="ruta intermedia simbólica|directorio"):
        verify_snapshot(res.manifest_path, _root(tmp_path))
