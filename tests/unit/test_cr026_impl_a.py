"""CR026-IMPL-A (CR-026, DEC-027; contrato v1.14): AC-015-4, AC-015-10, TC-ML-017, TC-ML-031 (a–h, j–l).
Solo datos sintéticos y temporales; sin red. Las constantes aprobadas (digest, tope) se sustituyen con monkeypatch
SOLO en pruebas; la lista real se verifica contra su digest en `test_real_allowlist_*`."""
import copy
import hashlib
import json
import struct
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from swingpilot.market_data import BinancePublicClient, Candle, CandleError, PublicApiError, SyntheticTransport  # noqa: E402
from swingpilot.market_data.candles import candle_violations, interval_ms  # noqa: E402
from swingpilot.research import c3_policy as C3  # noqa: E402
from swingpilot.research import snapshot as SN  # noqa: E402
from swingpilot.research.c3_policy import C3Authorization, C3PolicyError  # noqa: E402
from swingpilot.research.snapshot import ReservedWindow, SnapshotError, build_snapshot  # noqa: E402
from test_snapshot import D_DEV, H, MISSING, START, DAY_MS, SmallBinance  # noqa: E402

REAL = Path(__file__).resolve().parents[2] / "implementation" / "d4_profile_c3_allowlist_candidate.jsonl"
AUTH = C3Authorization("OWNER-TEST-SYNTHETIC")
T1D = START + 100 * DAY_MS
T4A, T4B = START + 150 * DAY_MS + 8 * H, START + 151 * DAY_MS
T1A, T1B = START + 20 * DAY_MS + 5 * H, START + 40 * DAY_MS + 3 * H
REPORTED = {("1d", T1D): T1D + DAY_MS - 1 - 5000, ("4h", T4A): T4A + 4 * H - 1 - 60000, ("4h", T4B): T4B,
            ("1h", T1A): T1A + H - 2, ("1h", T1B): T1B + 1234}


def rec(iv, t, reported):
    exp = t + interval_ms(iv) - 1
    return {"interval": iv, "open_time": t, "reported_close_time": reported, "expected_close_time": exp,
            "deviation_ms": reported - exp, "reason_code": "C3_EARLY_CLOSE"}


def ordered(records):
    return sorted(records, key=lambda r: (interval_ms(r["interval"]), r["open_time"]))


SYN = ordered([rec(iv, t, rep) for (iv, t), rep in REPORTED.items()])


def install(monkeypatch, tmp_path, records=SYN, caps=None, raw=None):
    """Instala una lista sintética como «aprobada» (solo pruebas: monkeypatch)."""
    data = raw if raw is not None else C3.canonical_lines(records, C3.ALLOWLIST_FIELDS)
    f = tmp_path / "allow.jsonl"
    f.write_bytes(data)
    monkeypatch.setattr(C3, "ALLOWLIST_PATH", f)
    monkeypatch.setattr(C3, "ALLOWLIST_SHA256", hashlib.sha256(data).hexdigest())
    monkeypatch.setattr(C3, "CAPS", caps or {"1d": 1, "4h": 2, "1h": 2})
    return data


class Anomalous(SmallBinance):
    def __init__(self, edits=None, **kw):
        super().__init__(**kw)
        self.edits = REPORTED if edits is None else edits      # {(iv, open): reported_close | callable(row)->row}
        self.extra_rows = {}

    def __call__(self, url):
        out = super().__call__(url)
        if not isinstance(out, list):
            return out
        rows = []
        for r in out:
            iv = dict(__import__("urllib.parse").parse.parse_qsl(__import__("urllib.parse").parse.urlparse(url).query))["interval"]
            e = self.edits.get((iv, r[0]))
            if callable(e):
                r = e(list(r))
            elif e is not None:
                r = list(r)
                r[6] = e
            rows.append(r)
            if (iv, r[0]) in self.extra_rows:
                rows.append(self.extra_rows[(iv, r[0])])
        return rows


def build(tmp, fb, sid="SNAP-TEST", auth=AUTH, windows=()):
    return build_snapshot(BinancePublicClient(transport=SyntheticTransport(fb)), sid, tmp / "var" / "snapshots",
                          tmp / "research" / "snapshots", d_dev=D_DEV, reserved_windows=list(windows),
                          injected_only=True, c3_authorization=auth)


def nothing_left(tmp, sid="SNAP-TEST"):
    return not (tmp / "research" / "snapshots" / f"{sid}.json").exists() and not (tmp / "var" / "snapshots" / sid).exists()


@pytest.fixture
def syn(monkeypatch, tmp_path):
    install(monkeypatch, tmp_path)
    return tmp_path


# --- lista permitida real: digest, serialización canónica, orden, conteos (§D; AC-015-10) --------------------

def test_real_allowlist_digest_and_structure():
    data = REAL.read_bytes()
    assert hashlib.sha256(data).hexdigest() == "0f251a400f1535ed483032d098865f4c937a5f0fa1d31d513482203de973c3dd"
    recs = C3.load_allowlist()
    assert len(recs) == 36
    assert {iv: sum(r["interval"] == iv for r in recs) for iv in ("1d", "4h", "1h")} == {"1d": 1, "4h": 21, "1h": 14}
    assert C3.canonical_lines(recs, C3.ALLOWLIST_FIELDS) == data and recs == ordered(recs)


def test_real_allowlist_modified_bytes_rejected():
    data = REAL.read_bytes()
    with pytest.raises(C3PolicyError, match="SHA-256"):
        C3.parse_allowlist(data.replace(b"1h", b"4h", 1))
    with pytest.raises(C3PolicyError, match="SHA-256"):
        C3.parse_allowlist(data[:-1])


def _mut(f):
    def go(recs):
        recs = copy.deepcopy(recs)
        return f(recs) or recs
    return go


STRUCT_CASES = {
    "duplicado": _mut(lambda r: r.append(copy.deepcopy(r[-1]))),
    "intervalo inesperado": _mut(lambda r: r[0].update(interval="15m")),
    "cierre esperado incorrecto": _mut(lambda r: r[0].update(expected_close_time=r[0]["expected_close_time"] + 1)),
    "desviación incorrecta": _mut(lambda r: r[0].update(deviation_ms=r[0]["deviation_ms"] - 1)),
    "reason_code": _mut(lambda r: r[0].update(reason_code="OTHER")),
    "tipo (str)": _mut(lambda r: r[0].update(open_time=str(r[0]["open_time"]))),
    "tipo (bool)": _mut(lambda r: r[0].update(deviation_ms=True)),
    "clave extra": _mut(lambda r: r[0].update(extra=1)),
    "fuera de orden": _mut(lambda r: r.reverse()),
    "no alineado": _mut(lambda r: r[0].update(open_time=r[0]["open_time"] + 1)),
    "cierre ≥ esperado (E6)": _mut(lambda r: r[0].update(reported_close_time=r[0]["expected_close_time"], deviation_ms=0)),
    "cierre < apertura (E6)": _mut(lambda r: r[0].update(reported_close_time=r[0]["open_time"] - 1,
                                                          deviation_ms=r[0]["open_time"] - 1 - r[0]["expected_close_time"])),
    "tope superado": _mut(lambda r: r.append(rec("1d", T1D + DAY_MS, T1D + DAY_MS))),
    "registro ausente (déficit)": _mut(lambda r: r.pop()),
}


@pytest.mark.parametrize("name", sorted(STRUCT_CASES))
def test_allowlist_invalid_content_rejected_even_with_matching_digest(monkeypatch, tmp_path, name):
    recs = STRUCT_CASES[name](SYN)
    raw = b"".join(json.dumps(r, sort_keys=True, separators=(",", ":")).encode() + b"\n" for r in recs)
    install(monkeypatch, tmp_path, raw=raw)
    with pytest.raises(C3PolicyError):
        C3.load_allowlist()


def test_allowlist_noncanonical_serialization_rejected(monkeypatch, tmp_path):
    raw = b"".join(json.dumps(r, sort_keys=True).encode() + b"\n" for r in SYN)      # separadores con espacio
    install(monkeypatch, tmp_path, raw=raw)
    with pytest.raises(C3PolicyError, match="canónica"):
        C3.load_allowlist()


# --- E1–E8 y estricto por defecto (TC-ML-031) -----------------------------------------------------------------

def test_strict_default_candle_and_client_unchanged(syn):
    t = START
    with pytest.raises(CandleError):
        Candle("1h", t, t + H - 2, 1.0, 2.0, 1.0, 1.5, 1.0)
    assert candle_violations("1h", t, t + H - 1, 1.0, 2.0, 1.0, 1.5, 1.0) == []
    assert [c for c, _ in candle_violations("1h", t, t + H - 2, 1.0, 2.0, 1.0, 1.5, 1.0)] == ["CLOSE_TIME_MISMATCH"]
    with pytest.raises(SnapshotError):                     # sin autorización: la anomalía aborta (ruta estricta)
        build(syn, Anomalous(), auth=None)
    assert nothing_left(syn)


def test_unauthorized_type_rejected(syn):
    with pytest.raises(SnapshotError, match="c3_authorization"):
        build(syn, Anomalous(), auth="yes")
    with pytest.raises(C3PolicyError):
        C3Authorization("  ")


ROW = [START, "10", "12", "9", "11", "5", START + H - 2]


def _part(row, server=START + 10 * H, end=START + 9 * H, allow=None, iv="1h"):
    return C3.partition_rows(iv, [[START - H] + ROW[1:6] + [START - 1], row], server_ms=server, end_open=end,
                             allow_by_key=allow or {})


@pytest.mark.parametrize("label,row", [
    ("E3 NaN parcial", [START, "10", "nan", "9", "11", "5", START + H - 2]),
    ("E3 infinito", [START, "10", "12", "9", "11", "inf", START + H - 2]),
    ("E3 volumen NaN", [START, "10", "12", "9", "11", "nan", START + H - 2]),
    ("E3 fila corta", [START, "10", "12"]),
    ("E3 no numérico", [START, "x", "12", "9", "11", "5", START + H - 2]),
    ("E5 OHLC + C3", [START, "10", "8", "9", "11", "5", START + H - 2]),
    ("E5 precio ≤ 0 + C3", [START, "10", "12", "0", "11", "5", START + H - 2]),
    ("E5 desalineada + C3", [START + 1, "10", "12", "9", "11", "5", START + H - 2]),
    ("E6 cierre posterior", [START, "10", "12", "9", "11", "5", START + H]),
    ("E6 cierre < apertura", [START, "10", "12", "9", "11", "5", START - 1]),
    ("E8 fuera de la lista", [START, "10", "12", "9", "11", "5", START + H - 2]),
])
def test_E_rejections_unit(label, row):
    with pytest.raises(C3PolicyError):
        _part(row)


def test_E4_closed_by_server_time_boundary():
    allow = {("1h", START): rec("1h", START, START + H - 2)}
    exp = START + H - 1                                     # cierre esperado de la fila
    for server in (exp, exp + 1):                           # igualdad y valor posterior: elegible (CR-026 §C: ≤)
        ok, ex = _part(ROW, server=server, allow=allow)
        assert len(ex) == 1 and len(ok) == 1 and ok[0].open_time == START - H
    with pytest.raises(C3PolicyError, match="E4"):          # exp − 1: aún no cerrada
        _part(ROW, server=exp - 1, allow=allow)


def test_E4_does_not_change_strict_candle_or_live_predicate():
    c = Candle("1h", START, START + H - 1, 1.0, 2.0, 1.0, 1.5, 1.0)
    assert not c.is_closed(START + H - 1) and c.is_closed(START + H)      # REQ-G-070: close_time < server (sin cambio)


def test_E2_duplicate_and_unordered_rows():
    with pytest.raises(C3PolicyError, match="E2"):
        C3.partition_rows("1h", [[START] + ROW[1:6] + [START + H - 1]] * 2, server_ms=START + 9 * H,
                          end_open=START + 5 * H, allow_by_key={})
    with pytest.raises(C3PolicyError, match="E2"):
        C3.partition_rows("1h", [[START + H] + ROW[1:6] + [START + 2 * H - 1], [START] + ROW[1:6] + [START + H - 1]],
                          server_ms=START + 9 * H, end_open=START + 5 * H, allow_by_key={})


def test_E7_edges_rejected_in_build(monkeypatch, tmp_path):
    first = START + 4 * H                                   # primera vela de 1h/4h (LISTING)
    last = D_DEV_MS_1H = SN._date_ms(D_DEV) - H
    for key, t in ((("1h", first), first), (("1h", last), last)):
        recs = ordered(SYN + [rec("1h", t, t + 10)])
        install(monkeypatch, tmp_path, recs, caps={"1d": 1, "4h": 2, "1h": 3})
        with pytest.raises(SnapshotError, match="E7"):
            build(tmp_path, Anomalous({**REPORTED, ("1h", t): t + 10}))
        assert nothing_left(tmp_path)


# --- construcción: NaN explícito, contadores, digests, manifiesto 2.1.0 ---------------------------------------

def test_controlled_exclusion_build_manifest_and_counters(syn):
    r = build(syn, Anomalous())
    m = r.manifest
    assert m["schema_version"] == "2.1.0" and SN.validate_manifest(m) is m
    pol = m["exclusion_policy"]
    assert pol["policy_id"] == C3.POLICY_C3 and pol["allowlist_sha256"] == C3.ALLOWLIST_SHA256
    assert [{k: e[k] for k in C3.ALLOWLIST_FIELDS} for e in pol["exclusions"]] == SYN
    assert pol["exclusions_digest"] == hashlib.sha256(C3.canonical_lines(pol["exclusions"], C3.EXCLUSION_FIELDS)).hexdigest()
    per = m["files"]["train_val"]["per_interval"]
    dig = m["files"]["train_val"]["canonical_digest"]
    assert {iv: per[iv]["excluded_early_close"] for iv in per} == {"1d": 1, "4h": 2, "1h": 2}
    orig = {"1d": 0, "4h": 1, "1h": 1}                       # MISSING: un hueco 4h y uno 1h, separados de las exclusiones
    for iv in per:
        assert per[iv]["original_gaps"] == orig[iv]
        assert per[iv]["nan_slots"] == per[iv]["original_gaps"] + per[iv]["excluded_early_close"] == per[iv]["gaps"]
        assert {k: per[iv][k] for k in ("rows", "gaps", "original_gaps", "excluded_early_close", "nan_slots")} == \
               {k: dig[iv][k] for k in ("rows", "gaps", "original_gaps", "excluded_early_close", "nan_slots")}
    assert m["gaps_total"] == {iv: per[iv]["nan_slots"] for iv in per}
    df = pd.read_parquet(r.data_dir / "train_val.parquet")
    for e in pol["exclusions"]:                              # ranura NaN explícita en su lugar de la rejilla
        row = df[(df["interval"] == e["interval"]) & (df["open_time"] == e["open_time"])]
        assert len(row) == 1 and row.iloc[0][SN._OHLCV].isna().all()
        assert int(row.iloc[0]["close_time"]) == e["expected_close_time"]
    for iv in ("1d", "4h", "1h"):                            # sin compresión de la rejilla
        sel = df[df["interval"] == iv]["open_time"].to_numpy()
        assert set(sel[1:] - sel[:-1]) == {interval_ms(iv)}
    assert SN.verify_snapshot(r.manifest_path, syn / "var" / "snapshots")["train_val"] == m["files"]["train_val"]["sha256"]
    SN.check_row_integrity(df)


def test_valid_candles_preserved_and_raw_row_hash_independent(syn):
    r = build(syn, Anomalous())
    df = pd.read_parquet(r.data_dir / "train_val.parquet")
    ok = df[df["close"].notna()]
    assert (ok["close_time"] == ok["open_time"] + ok["interval"].map(interval_ms) - 1).all()   # sin cierres sustituidos
    e = r.manifest["exclusion_policy"]["exclusions"][0]
    t, iv, close = e["open_time"], e["interval"], e["reported_close_time"]
    p = 1000 + (t // interval_ms(iv)) % 50                    # fila cruda sintética del transporte
    buf = bytes([len(iv)]) + iv.encode() + struct.pack(">d", float(t)) + struct.pack(">d", float(close))
    buf += b"".join(struct.pack(">d", float(x)) for x in (p, p + 5, p - 5, p + 1, 3.5))
    assert e["raw_row_sha256"] == hashlib.sha256(buf).hexdigest()


def test_digests_deterministic_across_builds(syn):
    a, b = build(syn, Anomalous(), "SNAP-TESTA"), build(syn, Anomalous(), "SNAP-TESTB")
    pa, pb = a.manifest["exclusion_policy"], b.manifest["exclusion_policy"]
    assert pa == pb and pa["exclusions_digest"] == pb["exclusions_digest"]
    assert a.manifest["files"]["train_val"]["canonical_digest"] == b.manifest["files"]["train_val"]["canonical_digest"]


def test_no_authorization_builds_none_policy(syn):
    r = build(syn, SmallBinance(), auth=None)
    m = r.manifest
    assert m["exclusion_policy"] == {"policy_id": "NONE", "allowlist_sha256": None,
                                     "exclusions_digest": hashlib.sha256(b"").hexdigest(), "exclusions": []}
    assert all(v["excluded_early_close"] == 0 and v["original_gaps"] == v["gaps"]
               for v in m["files"]["train_val"]["per_interval"].values())


# --- conjunto exacto y rechazo de la construcción con reversión (AC-015-10; TC-ML-031) -------------------------

def _without(key):
    return {k: v for k, v in REPORTED.items() if k != key}


EXACT = {
    "anomalía nueva": lambda: Anomalous({**REPORTED, ("1h", START + 60 * DAY_MS): START + 60 * DAY_MS + 5}),
    "anomalía ausente": lambda: Anomalous(_without(("1h", T1B))),
    "registro cambiado": lambda: Anomalous({**REPORTED, ("1h", T1A): T1A + H - 3}),
    "no C3 (OHLC)": lambda: Anomalous({**REPORTED, ("1h", T1A): lambda r: [r[0], r[1], "1", "1", "5", r[5], r[6] - 1]}),
    "C3 + OHLC": lambda: Anomalous({**REPORTED, ("4h", T4A): lambda r: [r[0], "9999", r[2], r[3], r[4], r[5], r[6] - 60000]}),
    "OHLCV no finito": lambda: Anomalous({**REPORTED, ("1h", T1A): lambda r: [r[0], r[1], r[2], r[3], r[4], "inf", r[6] - 1]}),
    "cierre posterior": lambda: Anomalous({**REPORTED, ("1h", T1A): T1A + H}),
    "intervalo inesperado": lambda: Anomalous({**REPORTED, ("1d", T1D + DAY_MS): T1D + DAY_MS + 7}),
}


@pytest.mark.parametrize("name", sorted(EXACT))
def test_exact_set_mismatch_rejects_and_rolls_back(syn, name):
    with pytest.raises(SnapshotError):
        build(syn, EXACT[name]())
    assert nothing_left(syn)
    assert not list((syn / "var" / "snapshots").glob(".tmp-*")) if (syn / "var" / "snapshots").exists() else True


def test_duplicate_observed_row_rejected(syn):
    fb = Anomalous()
    fb.extra_rows[("1h", T1A)] = [T1A, "1", "2", "1", "1", "1", T1A + H - 2, "0", 1, "0", "0", "0"]
    with pytest.raises(SnapshotError):
        build(syn, fb)
    assert nothing_left(syn)


def test_cap_exceeded_rejected(monkeypatch, tmp_path):
    install(monkeypatch, tmp_path, caps={"1d": 1, "4h": 2, "1h": 1})
    with pytest.raises(SnapshotError, match="lista permitida"):
        build(tmp_path, Anomalous())
    assert nothing_left(tmp_path)


def test_wrong_allowlist_digest_rejected_before_use(monkeypatch, tmp_path):
    install(monkeypatch, tmp_path)
    monkeypatch.setattr(C3, "ALLOWLIST_SHA256", "0" * 64)
    with pytest.raises(SnapshotError, match="SHA-256"):
        build(tmp_path, Anomalous())
    assert nothing_left(tmp_path)


def test_reserved_window_still_enforced_with_policy(syn):
    w = ReservedWindow("EXP-0001/OOS", SN._date_ms(D_DEV) - 5 * DAY_MS, SN._date_ms(D_DEV) + 5 * DAY_MS)
    with pytest.raises(SnapshotError):
        build(syn, Anomalous(), windows=[w])
    assert nothing_left(syn)


# --- manifiesto 2.1.0: validación estricta (§B.9.4) ------------------------------------------------------------

@pytest.fixture
def good(syn):
    return build(syn, Anomalous()).manifest


def _mm(good, f):
    m = copy.deepcopy(good)
    f(m)
    return m


MANIFEST_BAD = {
    "versión 2.0.0": lambda m: m.update(schema_version="2.0.0"),
    "versión futura": lambda m: m.update(schema_version="2.2.0"),
    "sin exclusion_policy": lambda m: m.pop("exclusion_policy"),
    "clave extra de política": lambda m: m["exclusion_policy"].update(extra=1),
    "policy_id desconocido": lambda m: m["exclusion_policy"].update(policy_id="OTHER"),
    "allowlist_sha256 alterado": lambda m: m["exclusion_policy"].update(allowlist_sha256="1" * 64),
    "exclusions_digest alterado": lambda m: m["exclusion_policy"].update(exclusions_digest="2" * 64),
    "raw_row_sha256 alterado": lambda m: m["exclusion_policy"]["exclusions"][0].update(raw_row_sha256="3" * 64),
    "exclusión eliminada": lambda m: m["exclusion_policy"]["exclusions"].pop(),
    "exclusión duplicada": lambda m: m["exclusion_policy"]["exclusions"].append(copy.deepcopy(m["exclusion_policy"]["exclusions"][-1])),
    "exclusión cambiada": lambda m: m["exclusion_policy"]["exclusions"][0].update(deviation_ms=-7),
    "política NONE con exclusiones": lambda m: m["exclusion_policy"].update(policy_id="NONE"),
    "contador incoherente": lambda m: m["files"]["train_val"]["per_interval"]["1h"].update(original_gaps=99),
    "gaps ≠ nan_slots": lambda m: m["files"]["train_val"]["per_interval"]["4h"].update(gaps=0),
    "digest sin contadores": lambda m: m["files"]["train_val"]["canonical_digest"]["1d"].pop("nan_slots"),
    "digest discrepa de per_interval": lambda m: m["files"]["train_val"]["canonical_digest"]["1h"].update(
        excluded_early_close=0, original_gaps=m["files"]["train_val"]["canonical_digest"]["1h"]["nan_slots"]),
    "contador no entero": lambda m: m["files"]["train_val"]["per_interval"]["1d"].update(excluded_early_close=True),
    "gaps_total incoherente": lambda m: m["gaps_total"].update({"1d": 5}),
}


@pytest.mark.parametrize("name", sorted(MANIFEST_BAD))
def test_manifest_2_1_0_malformed_rejected(good, name):
    with pytest.raises(SnapshotError):
        SN.validate_manifest(_mm(good, MANIFEST_BAD[name]))


def test_policy_none_manifest_must_have_zero_exclusions(syn):
    m = build(syn, SmallBinance(), auth=None).manifest
    SN.validate_manifest(m)
    bad = _mm(m, lambda x: x["files"]["train_val"]["per_interval"]["1h"].update(excluded_early_close=1, original_gaps=0))
    with pytest.raises(SnapshotError):
        SN.validate_manifest(bad)


def test_policy_object_boundaries():
    assert C3.EMPTY_EXCLUSIONS_DIGEST.startswith("e3b0c442")
    pol = {"policy_id": C3.POLICY_C3, "allowlist_sha256": C3.ALLOWLIST_SHA256, "exclusions_digest": "0" * 64, "exclusions": []}
    with pytest.raises(C3PolicyError, match="solo se admite en snapshots de desarrollo"):
        C3.validate_policy_object(pol, "evaluation", {"1d": 0, "4h": 0, "1h": 0})


def test_exclusion_slot_verified_against_file(good, syn):
    df = pd.read_parquet(syn / "var" / "snapshots" / "SNAP-TEST" / "train_val.parquet")
    SN._check_exclusion_slots(good, df)
    e = good["exclusion_policy"]["exclusions"][0]
    mask = (df["interval"] == e["interval"]) & (df["open_time"] == e["open_time"])
    bad = df.copy()
    bad.loc[mask, SN._OHLCV] = 1.0                              # la ranura ya no es NaN
    with pytest.raises(SnapshotError, match="ranuras? NaN"):
        SN._check_exclusion_slots(good, bad)
    with pytest.raises(SnapshotError):
        SN._check_exclusion_slots(good, df[~mask])


def test_real_snapshot_with_wrong_constant_cannot_validate(good):
    m = copy.deepcopy(good)                                      # sintética con constante sintética; bajo la constante real falla
    import swingpilot.research.c3_policy as c3
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(c3, "ALLOWLIST_SHA256", "0f251a400f1535ed483032d098865f4c" "937a5f0fa1d31d513482203de973c3dd")
        with pytest.raises(SnapshotError):
            SN.validate_manifest(m)


def test_no_c3_path_in_live_or_evaluation_modules():
    root = Path(__file__).resolve().parents[2] / "src" / "swingpilot"
    for rel in ("market_data/live.py", "market_data/stream.py", "market_data/store.py", "research/partitions.py",
                "research/window_evaluation.py"):
        assert "c3_policy" not in (root / rel).read_text() and "c3_authorization" not in (root / rel).read_text()
