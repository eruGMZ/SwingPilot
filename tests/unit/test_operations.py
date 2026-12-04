"""FEAT-026 — operación previa a la ejecución y backend de autorización (AC-026-1..4).

TC-OPS-STATE-001..003, TC-AUTH-001/002, TC-REC-001/003/004 (variante IMPL-4). Transporte falso;
sin Telegram, red, LLM, Binance ni órdenes.
"""
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests" / "unit"))

from swingpilot.audit import EventStore  # noqa: E402
from swingpilot.audit.event_store import RiskAuditStore  # noqa: E402
from swingpilot.operations import OperationError, OperationService, OperationStore, UnauthorizedOwner  # noqa: E402
from swingpilot.risk import RiskManager, reconstruct_decision  # noqa: E402
from swingpilot.risk.states import RiskStateMachine  # noqa: E402
from test_risk_manager import NOW, _Prov, proposal  # noqa: E402

OWNER = "owner-123"


class Clock:
    def __init__(self):
        self.now = NOW

    def __call__(self):
        return self.now


class FakeTransport:
    def __init__(self, fail=False):
        self.sent, self.fail, self.observed_states = [], fail, []
        self.store = None

    def send_request(self, request):
        if self.store is not None:   # TC-OPS-STATE-001: el estado ya consta persistido al enviar
            self.observed_states.append(self.store.get(request["operation_id"])["state"])
        if self.fail:
            raise ConnectionError("telegram caído")
        self.sent.append(request)
        return f"tg-{len(self.sent)}"


class Env:
    def __init__(self, tmp, *, fail=False, mode="PAPER"):
        self.tmp, self.clock = tmp, Clock()
        self.audit = RiskAuditStore(tmp / "audit.db")
        self.messages = EventStore(tmp / "messages.db")
        self.states = RiskStateMachine(tmp / "var" / "state.db", owner_id=OWNER, audit_store=self.audit, clock=self.clock)
        self.states.confirm_startup(OWNER)
        self.states.start_paper(D("20"))
        self.store = OperationStore(tmp / "var" / "ops.db")
        self.transport = FakeTransport(fail)
        self.transport.store = self.store
        self.mode = mode
        self.svc = self.service()

    def rm_factory(self, view):
        src = "PAPER_LEDGER" if self.mode == "PAPER" else "BINANCE"
        return RiskManager(account_provider=_Prov(src), lock_set=self.states, operation_store=view,
                           monthly_state=self.states, audit_store=self.audit, clock=self.clock, run_mode=self.mode)

    def service(self):
        return OperationService(store=self.store, risk_manager_factory=self.rm_factory, risk_states=self.states,
                                audit_store=self.audit, message_store=self.messages, transport=self.transport,
                                clock=self.clock, owner_id=OWNER, run_mode=self.mode)

    def types(self):
        return [r[0] for r in self.messages._db.execute("SELECT message_type FROM audit_events ORDER BY seq")]

    def authorized(self, p=None):
        op = self.svc.submit(p or proposal())
        self.svc.request_authorization(op["operation_id"])
        return self.svc.owner_response(op["operation_id"], OWNER, True)


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


# ------------------------------------------------------------- AC-026-1 máquina de estados
def test_happy_path_to_authorized_with_real_operation_id(env):
    op = env.svc.submit(proposal())
    oid = op["operation_id"]
    assert op["state"] == "RISK_APPROVED"
    env.svc.request_authorization(oid)
    res = env.svc.owner_response(oid, OWNER, True)
    assert res["state"] == "AUTHORIZED"
    assert [t[1] for t in env.store.transitions(oid) if t[2]] == ["PROPOSED", "RISK_APPROVED", "AWAITING_AUTH",
                                                                   "AWAITING_AUTH", "AUTHORIZED"]
    assert env.types().count("OPERATION_STATE_CHANGED") == 3
    evs = env.audit.by_operation(oid)                       # obligación: operation_id real en §6
    assert {"EQUITY_UPDATE", "TRADE_VALIDATION", "HUMAN_AUTHORIZATION"} <= {e["event_type"] for e in evs}
    assert reconstruct_decision([e for e in evs if e["event_type"] != "HUMAN_AUTHORIZATION"])["decision"] == "APPROVED"


def test_two_evaluations_same_correlation_reconstructed_by_operation(env):
    p1 = proposal()
    p2 = proposal(correlation_id=p1["correlation_id"], stop_loss_price=53000)
    a, b = env.svc.submit(p1), env.svc.submit(p2)
    assert reconstruct_decision(env.audit.by_operation(a["operation_id"]))["decision"] == "APPROVED"
    assert reconstruct_decision(env.audit.by_operation(b["operation_id"]))["decision"] == "APPROVED"


def test_risk_rejection_terminal(env):
    op = env.svc.submit(proposal(direction="SHORT"))
    assert op["state"] == "RISK_REJECTED"
    with pytest.raises(OperationError):
        env.svc.request_authorization(op["operation_id"])


def test_tc_ops_state_001_persisted_before_send(env):
    env.svc.request_authorization(env.svc.submit(proposal())["operation_id"])
    assert env.transport.observed_states == ["AWAITING_AUTH"]


def test_tc_ops_state_002_unlisted_transition_fail_closed(env):
    oid = env.svc.submit(proposal())["operation_id"]
    env.svc.request_authorization(oid)
    with pytest.raises(OperationError, match="MANUAL_REVIEW"):
        env.svc.transition(oid, "ENTRY_PENDING", "intento sin AUTHORIZED")
    assert env.store.get(oid)["state"] == "AWAITING_AUTH"
    assert "MANUAL_REVIEW" in env.states.states()
    assert env.store.transitions(oid)[-1][2] == 0          # registrada como rechazada
    assert env.store.get(oid)["last_error"]


def test_tc_ops_state_003_single_active_operation(env):
    env.authorized()                                        # una operación AUTHORIZED
    op2 = env.svc.submit(proposal(stop_loss_price=53500))
    assert op2["state"] == "RISK_REJECTED"                  # verificación 7 con el almacén real
    assert op2["record"]["risk_rejection"]["reasons"][0]["invariant"] == "INV-003"


def test_check_13_duplicate_with_real_store(env):
    p = proposal()
    env.svc.submit(p)
    dup = env.svc.submit(dict(p))
    assert dup["state"] == "RISK_REJECTED"
    assert dup["record"]["risk_rejection"]["reasons"][0]["description"].startswith("check 13:")


def test_requires_run_mode_and_owner(tmp_path):
    e = Env(tmp_path)
    with pytest.raises(ValueError):
        OperationService(store=e.store, risk_manager_factory=e.rm_factory, risk_states=e.states, audit_store=e.audit,
                         message_store=e.messages, transport=e.transport, clock=e.clock, owner_id=OWNER,
                         run_mode="RESEARCH")
    e.svc._rm_factory = lambda view: RiskManager(account_provider=_Prov("PAPER_LEDGER"), operation_store=view,
                                                 clock=e.clock)
    with pytest.raises(OperationError, match="run_mode"):
        e.svc.submit(proposal())


# ------------------------------------------------------------- AC-026-2 vigencia
def test_tc_auth_001_29_minutes_valid_31_expired(env):
    oid = env.svc.submit(proposal())["operation_id"]
    env.svc.request_authorization(oid)
    assert env.transport.sent[0]["valid_until_utc"] == "2026-12-03T12:30:00.000Z"
    env.clock.now = NOW + timedelta(minutes=29)
    assert env.svc.owner_response(oid, OWNER, True)["state"] == "AUTHORIZED"
    env.clock.now = NOW
    env.svc.revoke(oid, OWNER)                              # libera la verificación 7 para la segunda
    oid2 = env.svc.submit(proposal(stop_loss_price=53000))["operation_id"]
    env.svc.request_authorization(oid2)
    env.clock.now = NOW + timedelta(minutes=31)
    assert env.svc.owner_response(oid2, OWNER, True)["state"] == "AUTH_EXPIRED"
    assert "AUTHORIZATION_EXPIRED" in env.types()


def test_tc_auth_002_backend_clock_decides(env):
    oid = env.svc.submit(proposal())["operation_id"]
    env.svc.request_authorization(oid)
    env.clock.now = NOW + timedelta(minutes=30, seconds=1)   # aunque el cliente creyera estar en plazo
    assert env.svc.owner_response(oid, OWNER, True)["state"] == "AUTH_EXPIRED"


def test_expire_due_sweeps_awaiting(env):
    oid = env.svc.submit(proposal())["operation_id"]
    env.svc.request_authorization(oid)
    env.clock.now = NOW + timedelta(minutes=31)
    assert env.svc.expire_due() == [oid] and env.store.get(oid)["state"] == "AUTH_EXPIRED"


# ------------------------------------------------------------- AC-026-3 fallos de envío / escritura
def test_send_failure_invalidates_without_lock_and_notifies(tmp_path):
    e = Env(tmp_path, fail=True)
    oid = e.svc.submit(proposal())["operation_id"]
    res = e.svc.request_authorization(oid)
    assert res["state"] == "INVALIDATED" and e.states.states() == ["ACTIVE"]
    e.transport.fail = False
    oid2 = e.svc.submit(proposal(stop_loss_price=53000))["operation_id"]
    e.svc.request_authorization(oid2)
    assert any({k: v for k, v in n.items() if k != "id"} == {"type": "AUTHORIZATION_SEND_FAILED", "operation_id": oid}
               for n in e.transport.sent[0]["notifications"])


def test_tc_rec_003_write_failure_before_send_no_send(env):
    oid = env.svc.submit(proposal())["operation_id"]
    env.store._db.execute("CREATE TRIGGER no_write BEFORE UPDATE ON operations BEGIN SELECT RAISE(ABORT,'io'); END")
    with pytest.raises(sqlite3.DatabaseError):
        env.svc.request_authorization(oid)
    assert env.transport.sent == [] and env.transport.observed_states == []


# ------------------------------------------------------------- AC-026-4 revocación y arranque
def test_owner_revocation(env):
    oid = env.authorized()["operation_id"]
    assert env.svc.revoke(oid, OWNER)["state"] == "INVALIDATED"
    assert "AUTHORIZATION_INVALIDATED" in env.types()
    with pytest.raises(OperationError):
        env.svc.revoke(oid, OWNER)


def test_wrong_owner_rejected_audited_no_effect(env):
    oid = env.svc.submit(proposal())["operation_id"]
    env.svc.request_authorization(oid)
    with pytest.raises(UnauthorizedOwner):
        env.svc.owner_response(oid, "intruso", True)
    with pytest.raises(UnauthorizedOwner):
        env.svc.revoke(oid, "intruso")
    assert env.store.get(oid)["state"] == "AWAITING_AUTH"
    assert env.types().count("UNAUTHORIZED_APPROVAL_ATTEMPT") == 2
    assert [e["reason"] for e in env.audit.by_operation(oid) if e["event_type"] == "HUMAN_AUTHORIZATION"] == \
        ["UNAUTHORIZED_APPROVAL_ATTEMPT"] * 2


def test_tc_rec_001_004_startup_invalidates_pre_execution(tmp_path):
    e = Env(tmp_path)
    a = e.svc.submit(proposal())["operation_id"]                                         # RISK_APPROVED
    b = e.svc.submit(proposal(stop_loss_price=53000))["operation_id"]
    e.svc.request_authorization(b)                                                         # AWAITING_AUTH
    c = e.svc.submit(proposal(stop_loss_price=52000))["operation_id"]
    e.svc.request_authorization(c)
    e.svc.owner_response(c, OWNER, True)                                                   # AUTHORIZED
    e.store.close()
    e.store = OperationStore(tmp_path / "var" / "ops.db")                                  # reinicio
    e.svc = e.service()
    assert sorted(e.svc.startup_invalidate()) == sorted([a, b, c])
    assert {e.store.get(x)["state"] for x in (a, b, c)} == {"INVALIDATED"}
    assert e.types().count("AUTHORIZATION_INVALIDATED") == 2
    assert len(e.transport.sent) == 2                                                      # sin reenvío


def test_a1_startup_invalidates_proposed_without_manual_review(env):          # DEC-040 A1=B
    env.store.create("op-x", proposal(), "2026-12-03T12:00:00.000Z")
    assert env.svc.startup_invalidate() == ["op-x"]
    assert env.store.get("op-x")["state"] == "INVALIDATED" and "MANUAL_REVIEW" not in env.states.states()
    assert "REQ-G-038" in env.store.transitions("op-x")[-1][3]


def test_a1_generic_transition_still_rejects_proposed_to_invalidated(env):
    env.store.create("op-y", proposal(), "2026-12-03T12:00:00.000Z")
    with pytest.raises(OperationError):
        env.svc.transition("op-y", "INVALIDATED", "intento fuera del arranque")
    assert env.store.get("op-y")["state"] == "PROPOSED"


def test_d3_approval_while_other_active_invalidates_without_lock(env):         # DEC-040 D3=B
    b = env.svc.submit(proposal(stop_loss_price=53000))["operation_id"]
    env.svc.request_authorization(b)                    # b espera autorización
    a = env.authorized()["operation_id"]                # a pasa a AUTHORIZED primero
    res = env.svc.owner_response(b, OWNER, True)
    assert res["state"] == "INVALIDATED" and env.store.get(a)["state"] == "AUTHORIZED"
    assert "MANUAL_REVIEW" not in env.states.states()
    assert "AUTHORIZATION_INVALIDATED" in env.types()


def test_d4_reference_logged_as_record_update(env):
    oid = env.svc.submit(proposal())["operation_id"]
    env.svc.request_authorization(oid)
    last = env.store.transitions(oid)[-1]
    assert last[:2] == ("AWAITING_AUTH", "AWAITING_AUTH") and last[3].startswith("RECORD_UPDATE")
    assert env.store.get(oid)["record"]["auth_request"]["authorization_reference"] == "tg-1"
    assert env.types().count("OPERATION_STATE_CHANGED") == 2           # la actualización no es transición


def test_d5_message_sources_follow_catalog(env):
    oid = env.svc.submit(proposal())["operation_id"]
    env.svc.request_authorization(oid)
    with pytest.raises(UnauthorizedOwner):
        env.svc.owner_response(oid, "intruso", True)
    env.svc.revoke(oid, OWNER)
    rows = env.messages._db.execute("SELECT message_type, message_json FROM audit_events").fetchall()
    import json
    src = {t: json.loads(j)["source"] for t, j in rows}
    assert src["UNAUTHORIZED_APPROVAL_ATTEMPT"] == "telegram_bot"
    assert src["AUTHORIZATION_INVALIDATED"] == "execution_engine"
    assert src["OPERATION_STATE_CHANGED"] == "execution_engine"


# ------------------------------------------------------------- obligación: divergencia POSITION_OPEN
def test_position_divergence_activates_manual_review(env):
    assert env.svc.check_position_divergence() is False
    env.states.on_position_opened("op-ghost", D("54000"))   # la máquina cree que hay posición; el almacén no
    assert env.svc.check_position_divergence() is True
    assert "MANUAL_REVIEW" in env.states.states()
