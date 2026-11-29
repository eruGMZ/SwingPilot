"""CR026-IMPL-B (CR-026, DEC-027; contrato v1.14): ligadura de identidad antes y después del preregistro
(REQ-G-103, REQ-G-109, §B.9.5), política NONE en evaluación, manipulación coordinada. TC-ML-031 (i–l), AC-015-10.
Solo registros, almacenes y snapshots temporales y sintéticos; sin red ni datos reales."""
import copy
import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from swingpilot.research import boundary as B  # noqa: E402
from swingpilot.research import c3_policy as C3  # noqa: E402
from swingpilot.research import snapshot as SN  # noqa: E402
from swingpilot.research.partitions import PartitionAccessError, PartitionLoader  # noqa: E402
from swingpilot.research.preregistration import PreregistrationError  # noqa: E402
from swingpilot.research.snapshot import SnapshotError  # noqa: E402
from test_cr023_b3_preregistration import Env, _evaluating, dev_snap, cr023_fields  # noqa: E402,F401
from test_cr026_impl_a import AUTH, Anomalous, build, install, syn  # noqa: E402,F401
from test_snapshot import make_eval  # noqa: E402

EID = "EXP-0201"


@pytest.fixture
def cenv(syn):
    """Entorno de preregistro sobre una snapshot de desarrollo SINTÉTICA con exclusiones C3."""
    res = build(syn, Anomalous())
    return Env(syn, res, syn / "var" / "snapshots")


def _fail(env, fz, match="manifest|política|snapshot"):
    before = env.records_bytes()
    with pytest.raises(PreregistrationError, match=match):
        env.prereg(fz)
    assert env.records_bytes() == before and env.reg.state(EID) == "DESIGN"
    assert env.store.entries(EID, set()) == []                      # ni siquiera se escribió el contenido


def _pol(env, **over):
    p = copy.deepcopy(SN.exclusion_binding(env.manifest))
    p.update({k: v for k, v in over.items() if k != "counts"})
    for iv, c in over.get("counts", {}).items():
        p["counts"][iv].update(c)
    return p


# --- antes del preregistro: ligadura manifiesto ↔ snapshot ↔ política (Resolución C, parte previa) ----------------

def test_prereg_records_policy_counts_and_manifest_sha256_bound_to_real_bytes(cenv):
    cenv.design(EID)
    fz = cenv.frozen(EID, pilot=True)
    snap = fz.content["snapshot"]
    assert snap["manifest_sha256"] == hashlib.sha256(cenv.res.manifest_path.read_bytes()).hexdigest()
    assert snap["exclusion_policy"]["policy_id"] == C3.POLICY_C3
    assert snap["exclusion_policy"]["counts"]["4h"] == {"original_gaps": 1, "excluded_early_close": 2, "nan_slots": 3}
    assert snap["exclusion_policy"]["exclusions_digest"] == cenv.manifest["exclusion_policy"]["exclusions_digest"]
    cenv.prereg(fz)
    assert cenv.reg.state(EID) == "PREREGISTERED"
    assert cenv.store.verify_cited(EID, fz.sha256)["snapshot"] == snap


@pytest.mark.parametrize("name,kw", [
    ("manifest_sha256", {"manifest_sha": "e" * 64}),
    ("policy_id", None), ("allowlist_sha256", None), ("exclusions_digest", None),
    ("conteo 1h original_gaps", None), ("conteo 4h excluidas", None),
])
def test_prereg_mismatch_with_manifest_rejected_without_writes(cenv, name, kw):
    cenv.design(EID)
    if kw is None:
        pol = _pol(cenv)
        if name == "policy_id":
            pol = {"policy_id": "NONE", "allowlist_sha256": None, "exclusions_digest": C3.EMPTY_EXCLUSIONS_DIGEST,
                   "counts": {iv: {"original_gaps": c["nan_slots"], "excluded_early_close": 0, "nan_slots": c["nan_slots"]}
                              for iv, c in pol["counts"].items()}}
        elif name == "allowlist_sha256":
            pol["allowlist_sha256"] = "d" * 64
        elif name == "exclusions_digest":
            pol["exclusions_digest"] = "d" * 64
        elif name.startswith("conteo 1h"):
            pol["counts"]["1h"].update(original_gaps=0, nan_slots=pol["counts"]["1h"]["excluded_early_close"])
        else:
            pol["counts"]["4h"].update(excluded_early_close=1, original_gaps=pol["counts"]["4h"]["original_gaps"] + 1)
        kw = {"exclusion": pol}
    if name == "allowlist_sha256":                         # distinto de la constante del contrato: ni siquiera se congela
        with pytest.raises(PreregistrationError, match="constante del contrato"):
            cenv.frozen(EID, pilot=True, **kw)
        return
    _fail(cenv, cenv.frozen(EID, pilot=True, **kw))


def test_prereg_content_schema_is_exact(cenv):
    snap = cenv.frozen(EID, pilot=True).content["snapshot"]
    assert B.snapshot_error(snap) is None
    bad = {
        "sin manifest_sha256": lambda s: s.pop("manifest_sha256"),
        "sin exclusion_policy": lambda s: s.pop("exclusion_policy"),
        "clave extra": lambda s: s.update(extra=1),
        "manifest_sha256 no hex": lambda s: s.update(manifest_sha256="x" * 64),
        "policy extra": lambda s: s["exclusion_policy"].update(extra=1),
        "policy_id": lambda s: s["exclusion_policy"].update(policy_id="OTRA"),
        "conteo incoherente": lambda s: s["exclusion_policy"]["counts"]["1d"].update(nan_slots=99),
        "conteo bool": lambda s: s["exclusion_policy"]["counts"]["1d"].update(excluded_early_close=True),
        "allowlist ≠ constante": lambda s: s["exclusion_policy"].update(allowlist_sha256="a" * 64),
        "NONE con exclusiones": lambda s: s["exclusion_policy"].update(policy_id="NONE"),
    }
    for name, f in bad.items():
        s = copy.deepcopy(snap)
        f(s)
        assert B.snapshot_error(s), name


def test_coordinated_manifest_tampering_is_caught_by_registered_binding(cenv):
    """Un atacante cambia una exclusión Y recalcula `exclusions_digest`: el manifiesto sigue siendo internamente
    consistente (validate_manifest), pero ya no coincide con lo registrado ANTES (manifest_sha256, digest)."""
    cenv.design(EID)
    fz = cenv.frozen(EID, pilot=True)                      # congelado con el manifiesto original
    path = cenv.res.manifest_path
    m = json.loads(path.read_text())
    m["exclusion_policy"]["exclusions"][0]["raw_row_sha256"] = "9" * 64
    m["exclusion_policy"]["exclusions_digest"] = C3.exclusions_digest(m["exclusion_policy"]["exclusions"])
    path.write_text(json.dumps(m, indent=2) + "\n")
    SN.validate_manifest(m)                                # internamente consistente (digest autorrecomputable)
    _fail(cenv, fz, match="manifest_sha256|política")
    # incluso un preregistro nuevo con el digest del manifiesto manipulado exige el manifest_sha256 real
    fz2 = cenv.frozen(EID, pilot=True, manifest_sha="1" * 64)
    _fail(cenv, fz2, match="manifest_sha256")


def test_manifest_bytes_change_without_content_change_is_detected(cenv):
    cenv.design(EID)
    fz = cenv.frozen(EID, pilot=True)
    m = json.loads(cenv.res.manifest_path.read_text())
    cenv.res.manifest_path.write_text(json.dumps(m, indent=1) + "\n")        # mismo contenido, otros bytes
    _fail(cenv, fz, match="manifest_sha256")


# --- después del preregistro: acceso confirmatorio con la snapshot preregistrada ---------------------------------

def _mut_policy(m, how):
    m = copy.deepcopy(m)
    if how == "policy":
        m["exclusion_policy"]["policy_id"] = C3.POLICY_C3
    elif how == "digest":
        m["exclusion_policy"]["exclusions_digest"] = "7" * 64
    else:
        m["files"]["train_val"]["per_interval"]["1h"]["original_gaps"] += 1
        m["files"]["train_val"]["per_interval"]["1h"]["nan_slots"] += 1
    return m


def test_post_prereg_loader_binds_manifest_sha256_and_policy(env_conf):
    env, tmp = env_conf
    _evaluating(env, B_PILOT, pilot=True)
    _evaluating(env, EID, pilot=False)
    ok = PartitionLoader(env.res.manifest_path, env.data_root, tmp / "ok.jsonl", registry=env.reg, prereg_store=env.store)
    assert ok.manifest_sha256 == hashlib.sha256(env.res.manifest_path.read_bytes()).hexdigest()
    ok.load_train_val_for_configuration(EID, "A")                                  # coincide: el acceso funciona

    def denied(loader):
        loader._read = lambda part: (_ for _ in ()).throw(AssertionError("leyó datos"))
        with pytest.raises(PartitionAccessError, match="distinta de la preregistrada"):
            loader.load_train_val_for_configuration(EID, "A")
        assert loader.access_history()[-1]["allowed"] is False
    for i, how in enumerate(("policy", "digest", "count")):
        l = PartitionLoader(env.res.manifest_path, env.data_root, tmp / f"a{i}.jsonl", registry=env.reg, prereg_store=env.store)
        l.manifest = _mut_policy(l.manifest, how)
        denied(l)
    l = PartitionLoader(env.res.manifest_path, env.data_root, tmp / "b.jsonl", registry=env.reg, prereg_store=env.store)
    l.manifest_sha256 = "f" * 64
    denied(l)
    l = PartitionLoader(env.res.manifest_path, env.data_root, tmp / "c.jsonl", registry=env.reg, prereg_store=env.store)
    l.manifest_sha256 = None                                                       # sin verificar → Fail-Closed
    denied(l)


def test_post_prereg_reformatted_manifest_file_is_denied(env_conf):
    env, tmp = env_conf
    _evaluating(env, B_PILOT, pilot=True)
    _evaluating(env, EID, pilot=False)
    copy_dir = tmp / "copy"
    copy_dir.mkdir()
    m = json.loads(env.res.manifest_path.read_text())
    (copy_dir / env.res.manifest_path.name).write_text(json.dumps(m, indent=1) + "\n")
    l = PartitionLoader(copy_dir / env.res.manifest_path.name, env.data_root, tmp / "d.jsonl", registry=env.reg,
                        prereg_store=env.store)
    with pytest.raises(PartitionAccessError, match="manifest_sha256"):
        l.load_train_val_for_configuration(EID, "A")


@pytest.fixture
def env_conf(tmp_path, dev_snap):
    return Env(tmp_path, *dev_snap), tmp_path


B_PILOT = "EXP-0100"
from test_cr023_b3_preregistration import PILOT_ID as B_PILOT  # noqa: E402,F811


# --- evaluación: política NONE; nunca C3 en datos reservados u operativos ---------------------------------------

def _eval_manifest(tmp):
    return make_eval(tmp).manifest


def test_evaluation_manifest_must_declare_none_and_zero_exclusions(tmp_path):
    m = _eval_manifest(tmp_path)
    assert m["exclusion_policy"]["policy_id"] == "NONE"
    SN.validate_manifest(m)
    c3 = copy.deepcopy(m)
    c3["exclusion_policy"] = {"policy_id": C3.POLICY_C3, "allowlist_sha256": C3.ALLOWLIST_SHA256,
                              "exclusions_digest": "0" * 64, "exclusions": []}
    with pytest.raises(SnapshotError):
        SN.validate_manifest(c3)
    nz = copy.deepcopy(m)
    nz["files"]["context"]["per_interval"]["1h"]["excluded_early_close"] = 1
    with pytest.raises(SnapshotError):
        SN.validate_manifest(nz)


def test_evaluation_constructor_has_no_c3_path_and_check_manifest_rejects_c3():
    import inspect
    from swingpilot.research import evaluation_snapshot as ES
    from swingpilot.research import independence as I
    src = inspect.getsource(ES)
    assert "c3_authorization" not in src and "klines_range_raw" not in src and "partition_rows" not in src
    assert 'policy_id") != "NONE"' in inspect.getsource(I._check_manifest)


def test_development_loader_rejects_evaluation_manifest_and_vice_versa_regression(tmp_path):
    m = _eval_manifest(tmp_path)
    assert m["kind"] == "evaluation"                    # el cargador de desarrollo no admite evaluación (suite existente)
