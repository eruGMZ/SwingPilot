"""FEAT-026 — puerta de ejecución estructural (AC-026-5..7; INV-008; TC-INV-008-A/B; TC-AC-09 a–d;
TC-PARAM-001; TC-RM-14 en la frontera de la puerta; QA G1–G5 y DEC-040). Sin órdenes reales: el
veredicto, validado y consumido por verify_verdict, es lo único que la ruta de IMPL-5 aceptará.
"""
import ast
import copy
import dataclasses
import json
import pickle
import sqlite3
import sys
from datetime import timedelta
from decimal import Decimal as D
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests" / "unit"))

from swingpilot.operations import (ExecutionVerdict, GateRejected, OperationStore, OrderIntent,  # noqa: E402
                                   VerdictInvalid, execution_gate, verify_verdict)
from swingpilot.operations.gate import authorization_hash  # noqa: E402
from swingpilot.operations.service import OperationError  # noqa: E402
from test_operations import NOW, OWNER, Env  # noqa: E402
from test_risk_manager import proposal  # noqa: E402

STEP = D("0.00001")


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


def gate(env, oid, *, qty=D("0.00184"), price=D("55000"), instrument="BTC/USDT", direction="LONG"):
    return execution_gate(OrderIntent(oid, instrument, direction, qty, price), service=env.svc, step_size=STEP)


def gate_events(env, oid):
    return [e for e in env.audit.by_operation(oid) if e["inputs"].get("stage") == "EXECUTION_GATE"]


def state(env, oid):
    return env.store.get(oid)["state"]


def test_valid_authorization_produces_verdict_and_is_audited(env):
    oid = env.authorized()["operation_id"]
    v = gate(env, oid)
    assert type(v) is ExecutionVerdict and v.quantity == D("0.00184") and v.stop_loss_min == D("54000")
    assert gate_events(env, oid)[-1]["decision"] == "APPROVED"
    assert env.store.get(oid)["record"]["verdict"]["verdict_id"] == v.verdict_id
    verify_verdict(v, store=env.store, to_state="ENTRY_PENDING")       # gancho de IMPL-5
    assert state(env, oid) == "ENTRY_PENDING"


# ------------------------------------------------------------- TC-AC-09 (a–d)
def test_tc_ac_09_a_without_human_authorization(env):          # TC-INV-008-A
    oid = env.svc.submit(proposal())["operation_id"]
    with pytest.raises(GateRejected, match="RISK_APPROVED"):
        gate(env, oid)
    assert gate_events(env, oid)[-1]["decision"] == "REJECTED"


def test_tc_ac_09_b_expired_authorization(env):               # TC-INV-008-B
    oid = env.authorized()["operation_id"]
    env.clock.now = NOW + timedelta(minutes=30, seconds=1)
    with pytest.raises(GateRejected, match="vencida"):
        gate(env, oid)
    assert state(env, oid) == "INVALIDATED"                     # G4: material


def _tamper(env, oid, fn):
    rec = json.loads(json.dumps(env.store.get(oid)["record"]))
    fn(rec)
    env.store._db.execute("DROP TRIGGER IF EXISTS x")
    with env.store._db:
        env.store._db.execute("UPDATE operations SET record_json=? WHERE operation_id=?", (json.dumps(rec), oid))


def test_tc_ac_09_c_authorization_of_another_proposal(env):
    oid = env.authorized()["operation_id"]
    _tamper(env, oid, lambda r: r["risk_approval"].update(proposal_id="otra-propuesta"))
    with pytest.raises(GateRejected, match="otra propuesta"):
        gate(env, oid)
    assert state(env, oid) == "INVALIDATED" and "MANUAL_REVIEW" in env.states.states()


def test_tc_ac_09_d_authorization_invalidated_at_restart(env, tmp_path):
    oid = env.authorized()["operation_id"]
    env.store.close()
    env.store = OperationStore(tmp_path / "var" / "ops.db")
    env.svc = env.service()
    env.svc.startup_invalidate()
    with pytest.raises(GateRejected, match="INVALIDATED"):
        gate(env, oid)


# ------------------------------------------------------------- AC-026-5 / G2 integridad
@pytest.mark.parametrize("path,value", [("max_quantity", "0.5"), ("valid_until_utc", "2027-01-01T00:00:00.000Z"),
                                        ("entry_max", "60000"), ("stop_loss_min", "1")])
def test_tampered_record_rejected(env, path, value):
    oid = env.authorized()["operation_id"]
    _tamper(env, oid, lambda r: (r["human_authorization"]["price_limits"] if path in ("entry_max", "stop_loss_min")
                                 else r["human_authorization"]).__setitem__(path, value))
    with pytest.raises(GateRejected, match="hash|valid_until_utc"):
        gate(env, oid)
    assert state(env, oid) == "INVALIDATED" and "MANUAL_REVIEW" in env.states.states()


def test_g2_record_and_hash_rewritten_together_rejected_by_audit_event(env):
    oid = env.authorized()["operation_id"]

    def rewrite(r):
        ha = r["human_authorization"]
        ha["max_quantity"] = "0.5"
        r["authorization_hash"] = authorization_hash({
            "risk_authorization_id": ha["risk_authorization_id"], "proposal_id": r["risk_approval"]["proposal_id"],
            "max_quantity": ha["max_quantity"], "entry_max": ha["price_limits"]["entry_max"],
            "stop_loss_min": ha["price_limits"]["stop_loss_min"], "valid_until_utc": ha["valid_until_utc"]})
    _tamper(env, oid, rewrite)
    with pytest.raises(GateRejected, match="HUMAN_AUTHORIZATION"):
        gate(env, oid, qty=D("0.4"))
    assert state(env, oid) == "INVALIDATED" and "MANUAL_REVIEW" in env.states.states()


# ------------------------------------------------------------- AC-026-6 re-verificaciones
@pytest.mark.parametrize("kw,msg", [(dict(instrument="ETH/USDT"), "instrumento"), (dict(direction="SHORT"), "dirección"),
                                    (dict(qty=D("0.00185")), "cantidad"), (dict(qty=D("0")), "cantidad"),
                                    (dict(qty=D("NaN")), "cantidad")])
def test_order_must_match_authorization(env, kw, msg):
    oid = env.authorized()["operation_id"]
    with pytest.raises(GateRejected, match=msg):
        gate(env, oid, **kw)
    assert state(env, oid) == "INVALIDATED"


@pytest.mark.parametrize("price,ok", [(D("55000"), True), (D("54725"), True), (D("55276"), False), (D("54724"), False)])
def test_tc_param_001_price_tolerance_half_percent(env, price, ok):
    oid = env.authorized()["operation_id"]
    if ok:
        assert gate(env, oid, price=price).price == price
    else:
        with pytest.raises(GateRejected, match="0.5 %"):
            gate(env, oid, price=price)


def test_g3_loss_to_stop_bound_above_entry(env):
    oid = env.authorized()["operation_id"]
    with pytest.raises(GateRejected, match="pérdida hasta el stop"):
        gate(env, oid, price=D("55100"))                    # Q_max × (55100 − 54000) > Q_max × 1000
    oid2 = env.authorized(proposal(stop_loss_price=53900))["operation_id"]   # Q_max = 0.00170
    q = D("0.00155")                      # 0.00155 × 1200 ≤ 0.00170 × 1100: pérdida dentro de lo autorizado
    assert gate(env, oid2, qty=q, price=D("55100")).price == D("55100")


def test_g4_retry_after_material_rejection_is_rejected(env):
    oid = env.authorized()["operation_id"]
    with pytest.raises(GateRejected, match="0.5 %"):
        gate(env, oid, price=D("56000"))
    assert state(env, oid) == "INVALIDATED"
    with pytest.raises(GateRejected, match="INVALIDATED"):
        gate(env, oid, price=D("55000"))                    # precio de nuevo en tolerancia


def test_g4_expired_authorized_frees_single_active_slot(env):
    oid = env.authorized()["operation_id"]
    env.clock.now = NOW + timedelta(minutes=31)
    assert env.svc.expire_due() == [oid] and state(env, oid) == "INVALIDATED"
    assert env.store.in_states(("AUTHORIZED",)) == []


def test_risk_conditions_rechecked_at_execution(env):              # REQ-G-042
    oid = env.authorized()["operation_id"]
    env.states.activate_data_unavailable("FX vencido")
    with pytest.raises(GateRejected, match="DATA_UNAVAILABLE"):
        gate(env, oid)
    assert state(env, oid) == "INVALIDATED"


def test_transient_error_leaves_state_unchanged(env):
    oid = env.authorized()["operation_id"]

    class Boom:
        def active_locks(self):
            raise RuntimeError("db")
    env.svc.risk_states = Boom()
    with pytest.raises(GateRejected, match="FAIL_CLOSED"):
        gate(env, oid)
    assert gate_events(env, oid)[-1]["decision"] == "BLOCKED" and state(env, oid) == "AUTHORIZED"


def test_owner_comes_from_config_not_caller(env):
    import inspect
    assert "owner_id" not in inspect.signature(execution_gate).parameters
    oid = env.authorized()["operation_id"]
    env.svc.owner_id = "otro-propietario"                     # configuración cambiada tras autorizar
    with pytest.raises(GateRejected, match="identidad"):
        gate(env, oid)
    assert "MANUAL_REVIEW" in env.states.states()


# ------------------------------------------------------------- G1 veredicto infalsificable
@pytest.fixture
def verdict(env):
    oid = env.authorized()["operation_id"]
    return gate(env, oid)


def test_direct_construction_rejected():
    with pytest.raises(TypeError):
        ExecutionVerdict("v", "op", "h", "r", "BTC/USDT", "LONG", D("1"), D("1"), D("1"), "t")


def test_forgery_replace(env, verdict):
    with pytest.raises(TypeError):
        dataclasses.replace(verdict, quantity=D("99"))


def test_forgery_subclass():
    with pytest.raises(TypeError):
        class Fake(ExecutionVerdict):  # noqa: F841
            def __post_init__(self):
                pass


def test_forgery_object_new_and_setattr(env, verdict):
    fake = object.__new__(ExecutionVerdict)
    for f in dataclasses.fields(ExecutionVerdict):
        object.__setattr__(fake, f.name, getattr(verdict, f.name))
    object.__setattr__(fake, "quantity", D("99"))
    with pytest.raises(VerdictInvalid):
        verify_verdict(fake, store=env.store, to_state="ENTRY_PENDING")


def test_forgery_mutating_legitimate_verdict(env, verdict):
    object.__setattr__(verdict, "quantity", D("99"))
    with pytest.raises(VerdictInvalid):
        verify_verdict(verdict, store=env.store, to_state="ENTRY_PENDING")


def test_forgery_pickle_and_copy(verdict):
    for f in (pickle.dumps, copy.copy, copy.deepcopy):
        with pytest.raises(TypeError):
            f(verdict)


def test_verdict_single_use(env, verdict):
    verify_verdict(verdict, store=env.store, to_state="ENTRY_PENDING")
    with pytest.raises(VerdictInvalid):
        verify_verdict(verdict, store=env.store, to_state="ENTRY_PENDING")


def test_verify_rejects_non_verdict_type(env, verdict):
    class Look:
        pass
    with pytest.raises(VerdictInvalid):
        verify_verdict(Look(), store=env.store, to_state="ENTRY_PENDING")


def test_older_verdict_superseded_by_new_gate_call(env):
    oid = env.authorized()["operation_id"]
    v1 = gate(env, oid)
    v2 = gate(env, oid)
    with pytest.raises(VerdictInvalid):
        verify_verdict(v1, store=env.store, to_state="ENTRY_PENDING")
    verify_verdict(v2, store=env.store, to_state="ENTRY_PENDING")


# ------------------------------------------------------------- única ruta a ENTRY_PENDING (AC-028-2)
def _by_service(env, oid):
    with pytest.raises(OperationError, match="solo la puerta"):
        env.svc.transition(oid, "ENTRY_PENDING", "atajo sin veredicto")
    assert "MANUAL_REVIEW" in env.states.states()
    last = env.store.transitions(oid)[-1]
    assert last[:3] == ("AUTHORIZED", "ENTRY_PENDING", 0) and "solo la puerta" in last[3]


def _by_store(env, oid):
    with pytest.raises(PermissionError, match="veredicto"):
        env.store.write_transition(oid, "AUTHORIZED", "ENTRY_PENDING", env.store.get(oid)["record"], "atajo", "t")


@pytest.mark.parametrize("attempt", [_by_service, _by_store])
@pytest.mark.parametrize("issued", [False, True])
def test_entry_pending_unreachable_without_consuming_verdict(env, attempt, issued):
    oid = env.authorized()["operation_id"]
    if issued:
        gate(env, oid)
    attempt(env, oid)
    assert state(env, oid) == "AUTHORIZED"
    if issued:
        assert env.store.get(oid)["record"]["verdict"]["consumed"] is False


def test_legitimate_consumption_still_works(env):
    oid = env.authorized()["operation_id"]
    verify_verdict(gate(env, oid), store=env.store, to_state="ENTRY_PENDING")
    assert state(env, oid) == "ENTRY_PENDING"


# ------------------------------------------------------------- G5 regla 4 en la base
def test_g5_single_active_enforced_by_db_with_two_connections(env, tmp_path):
    a = env.authorized()["operation_id"]
    other = OperationStore(tmp_path / "var" / "ops.db")      # segunda conexión
    other.create("op-b", proposal(stop_loss_price=53000), "t")
    with other._db:
        other._db.execute("UPDATE operations SET state='AWAITING_AUTH' WHERE operation_id='op-b'")
    with pytest.raises(sqlite3.IntegrityError):
        other.write_transition("op-b", "AWAITING_AUTH", "AUTHORIZED", {"proposal": {}}, "carrera", "t")
    assert state(env, a) == "AUTHORIZED" and other.get("op-b")["state"] == "AWAITING_AUTH"
    other.close()


# ------------------------------------------------------------- consumo único y escritor único de verdict
def test_authorization_cannot_be_consumed_twice(env):
    oid = env.authorized()["operation_id"]
    verify_verdict(gate(env, oid), store=env.store, to_state="ENTRY_PENDING")
    with pytest.raises(GateRejected) as e:
        gate(env, oid)
    assert e.value.kind == "STATE" and state(env, oid) == "ENTRY_PENDING"


def test_gate_rejects_consumed_verdict_flag_without_state_change(env):
    oid = env.authorized()["operation_id"]
    gate(env, oid)
    with env.store._db:
        env.store._db.execute("UPDATE operations SET record_json=json_set(record_json,'$.verdict.consumed',"
                              "json('true')) WHERE operation_id=?", (oid,))
    with pytest.raises(GateRejected) as e:
        gate(env, oid)
    assert e.value.kind == "STATE" and state(env, oid) == "AUTHORIZED"


def test_verify_requires_entry_pending(env, verdict):
    for bad in (None, "AUTHORIZED"):
        with pytest.raises(VerdictInvalid):
            verify_verdict(verdict, store=env.store, to_state=bad)
    with pytest.raises(TypeError):
        verify_verdict(verdict, store=env.store)                  # sin valor por defecto


def test_consume_logs_real_timestamp(env, verdict):
    verify_verdict(verdict, store=env.store, to_state="ENTRY_PENDING")
    ts = env.store._db.execute("SELECT ts_utc FROM operation_transitions WHERE reason LIKE 'VERDICT_CONSUMED%'"
                               ).fetchone()[0]
    assert ts.endswith("Z") and ts[:4].isdigit()


def test_update_record_cannot_forge_verdict(env, verdict):
    oid = verdict.operation_id
    rec = env.store.get(oid)["record"]
    for forged in (dict(rec, verdict=dict(rec["verdict"], consumed=False, digest="x")),
                   {k: x for k, x in rec.items() if k != "verdict"}):
        with pytest.raises(PermissionError):
            env.store.update_record(oid, "AUTHORIZED", forged, "falsificación", "t")
        with pytest.raises(PermissionError):
            env.store.write_transition(oid, "AUTHORIZED", "INVALIDATED", forged, "falsificación", "t")
    assert env.store.get(oid)["record"]["verdict"] == rec["verdict"]


def test_digest_mismatch_does_not_consume(env, verdict):
    oid = verdict.operation_id
    assert env.store.consume_verdict(oid, verdict.verdict_id, "0" * 64, "ENTRY_PENDING", "t") is False
    assert env.store.get(oid)["record"]["verdict"]["consumed"] is False and state(env, oid) == "AUTHORIZED"


def test_stop_not_below_entry_is_integrity(env):
    oid = env.authorized()["operation_id"]
    _tamper(env, oid, lambda r: r["human_authorization"]["price_limits"].update(stop_loss_min="56000"))
    with pytest.raises(GateRejected) as e:
        gate(env, oid)
    assert e.value.kind == "INTEGRITY" and "stop_loss_min" in str(e.value)


def test_valid_until_mismatch_is_integrity(env):
    oid = env.authorized()["operation_id"]
    _tamper(env, oid, lambda r: r["auth_request"].update(valid_until_utc="2099-01-01T00:00:00.000Z"))
    with pytest.raises(GateRejected) as e:
        gate(env, oid)
    assert e.value.kind == "INTEGRITY" and "valid_until_utc" in str(e.value)


# ------------------------------------------------------------- estructura: única ruta (TC-INV-008, INV-008)
_FORBIDDEN_CALLS = {("dataclasses", "replace"), ("copy", "copy"), ("copy", "deepcopy"), ("pickle", "dumps"),
                    ("pickle", "loads"), ("object", "__setattr__"), ("object", "__new__")}
_SECRET_NAMES = ("_GATE_TOKEN", "_mint")
# Usos preexistentes y legítimos de llamadas vigiladas en módulos ajenos a operaciones (dataclasses
# congeladas propias, copias defensivas, "verdict" de investigación). La exención solo vale si el
# módulo no referencia swingpilot.operations ni ExecutionVerdict.
_ALLOWED = {
    "src/swingpilot/contracts/agents.py": {"copy.deepcopy"},
    "src/swingpilot/engines/schemas.py": {"copy.deepcopy"},
    "src/swingpilot/research/partitions.py": {"copy.deepcopy", "object.__setattr__"},
    "src/swingpilot/research/result_serialization.py": {"object.__setattr__"},
    "src/swingpilot/research/experiments.py": {"copy.deepcopy", "object.__setattr__", "verdict-key"},
}


def _is_verdict_key(k) -> bool:
    return isinstance(k, ast.Constant) and k.value == "verdict"


def scan_source(src: str, relpath: str) -> list[str]:
    """Exploración estática real de un módulo de src/. Devuelve los infractores encontrados."""
    tree = ast.parse(src)
    p = Path(relpath)
    is_gate = p.name == "gate.py" and p.parent.name == "operations"
    is_store = p.name == "store.py" and p.parent.name == "operations"
    gate_fn = next((n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "execution_gate"),
                   None) if is_gate else None
    inside = {id(n) for n in ast.walk(gate_fn)} if gate_fn else set()
    touches_ops = "swingpilot.operations" in src or "ExecutionVerdict" in src
    allowed = set() if touches_ops else _ALLOWED.get(p.as_posix(), set())
    aliases = {"ExecutionVerdict"} | {a.asname for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
                                      for a in n.names if a.name == "ExecutionVerdict" and a.asname}
    out = []
    for node in ast.walk(tree):
        loc = f"{relpath}:{getattr(node, 'lineno', '?')}"
        if isinstance(node, ast.Call):
            fn = node.func
            name = fn.id if isinstance(fn, ast.Name) else fn.attr if isinstance(fn, ast.Attribute) else None
            if name == "ExecutionVerdict" and id(node) not in inside:
                out.append(loc + " construcción")
            if not is_gate and isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name) \
                    and (fn.value.id, fn.attr) in _FORBIDDEN_CALLS and f"{fn.value.id}.{fn.attr}" not in allowed:
                out.append(loc + f" {fn.value.id}.{fn.attr}")
            if name == "_gate_write_verdict" and not is_gate and not is_store:
                out.append(loc + " escritor de verdict")
            if not (is_gate or is_store) and "verdict-key" not in allowed and \
                    any(k.arg == "verdict" for k in node.keywords):
                out.append(loc + " escritura de clave verdict")
        if isinstance(node, ast.ClassDef) and any(
                (isinstance(b, ast.Name) and b.id in aliases) or
                (isinstance(b, ast.Attribute) and b.attr == "ExecutionVerdict") for b in node.bases):
            out.append(loc + " subclase")
        if is_gate:
            continue
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for a in node.names:
                if a.name in _SECRET_NAMES or (a.name == "ExecutionVerdict" and a.asname):
                    out.append(loc + f" import {a.name} as {a.asname}")
        if isinstance(node, ast.Attribute) and (node.attr in _SECRET_NAMES or node.attr == "__globals__"):
            out.append(loc + f" atributo {node.attr}")
        if isinstance(node, ast.Name) and node.id in _SECRET_NAMES:
            out.append(loc + f" {node.id}")
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and \
                any(n in node.value for n in _SECRET_NAMES):
            out.append(loc + " acceso dinámico por nombre")
        if not is_store and "verdict-key" not in allowed:
            if isinstance(node, ast.Dict) and any(_is_verdict_key(k) for k in node.keys):
                out.append(loc + " escritura de clave verdict")
            if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store) and _is_verdict_key(node.slice):
                out.append(loc + " escritura de clave verdict")
    return out


def test_static_only_execution_gate_builds_verdict():
    offenders = []
    for f in (ROOT / "src").rglob("*.py"):
        offenders += scan_source(f.read_text(), str(f.relative_to(ROOT)))
    assert offenders == []


def test_static_scan_detects_planted_forgery():
    """La exploración estática no es vacía: el escáner real detecta cada vector plantado."""
    planted = ("from swingpilot.operations.gate import _GATE_TOKEN\n"
               "from swingpilot.operations.gate import _mint\n"
               "from swingpilot.operations import ExecutionVerdict as EV\n"
               "import copy, dataclasses, object_tools, swingpilot.operations.gate as g\n"
               "class F(EV): pass\n"
               "x = g._GATE_TOKEN\n"
               "y = dataclasses.replace(v, quantity=1)\n"
               "z = ExecutionVerdict(1)\n"
               "w = getattr(g, '_GATE_TOKEN')\n"
               "a = getattr(g, '_mint')\n"
               "b = vars(g)['_GATE_TOKEN']\n"
               "c = f.__globals__\n"
               "d = object.__new__(EV)\n"
               "copy.copy(v)\n"
               "rec['verdict'] = {}\n"
               "r2 = {'verdict': 1}\n"
               "r3 = dict(rec, verdict=1)\n"
               "store._gate_write_verdict('op', rec, 't')\n")
    found = scan_source(planted, "src/swingpilot/elsewhere.py")
    for kind in ("import _GATE_TOKEN", "import _mint", "import ExecutionVerdict", "subclase", "atributo _GATE_TOKEN",
                 "dataclasses.replace", "construcción", "acceso dinámico", "atributo __globals__", "object.__new__",
                 "copy.copy", "escritura de clave verdict", "escritor de verdict"):
        assert any(kind in o for o in found), kind
    lines = {int(o.split(":")[1].split()[0]) for o in found}
    assert lines == set(range(1, 19)) - {4}, sorted(lines)      # cada línea con vector, salvo el import plano
    # la exención por archivo se anula si el módulo toca operaciones
    assert scan_source("import copy\nfrom swingpilot.operations import x\ncopy.deepcopy(v)\n",
                       "src/swingpilot/research/experiments.py")


def test_tc_rm_14_no_verdict_without_human_approval(env):
    """TC-RM-14: RISK_APPROVED con requires_human_approval no basta; solo la puerta tras AUTHORIZED."""
    op = env.svc.submit(proposal())
    assert op["record"]["risk_approval"]["requires_human_approval"] is True
    with pytest.raises(GateRejected):
        gate(env, op["operation_id"])
    env.svc.request_authorization(op["operation_id"])
    with pytest.raises(GateRejected, match="AWAITING_AUTH"):
        gate(env, op["operation_id"])
