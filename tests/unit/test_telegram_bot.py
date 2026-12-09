"""FEAT-027 — Telegram Bot: autorización y avisos (AC-027-1, 3, 4, 5; TC-FLOW-003; TC-AC-06 parte
Telegram; REQ-G-038, 039). Solo transporte falso (DEC-038 Q51): sin red, sin bot real."""
import json
import sys
from datetime import timedelta
from decimal import Decimal as D
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests" / "unit"))

from swingpilot.risk.states import LOSS_STREAK_STEPS, RiskStateMachine  # noqa: E402
from swingpilot.telegram import TelegramBot, budget_warning_notifier  # noqa: E402
from test_operations import NOW, OWNER, Env  # noqa: E402
from test_risk_manager import proposal  # noqa: E402

CHAT = "chat-1"
EVID = {"verified": "reconciliación", "timestamp_utc": "2026-12-03T12:00:00Z", "source": "PAPER_LEDGER"}
ANALYSIS = {
    "risk_analysis": {"hidden_risks": ["liquidez baja el fin de semana"],
                      "entry_stop_target_inconsistencies": [], "external_event_exposure": ["dato de empleo EE. UU."],
                      "operational_data_risks": [], "challenged_assumptions": ["la tendencia diaria continúa"],
                      "advisory_only": True},
    "synthesis": {"decision": "TRADE_PROPOSAL", "missing_data": ["macro_analyst: calendario incompleto"],
                  "trade_proposal": {"conflicting_signals": ["Market alcista vs Macro riesgo alto"],
                                     "uncertainty_notes": "confianza media"},
                  "agent_summaries": {"market_analyst": {"key_finding": "alcista", "confidence": "MEDIUM"},
                                      "macro_analyst": {"key_finding": "riesgo alto", "confidence": "HIGH"}}},
}


class FakeTelegram:
    """Transporte falso: registra envíos y desactivaciones; puede fallar a voluntad."""

    def __init__(self):
        self.sent, self.disabled, self.fail = [], [], False

    def send_message(self, chat_id, text, buttons=None):
        if self.fail:
            raise ConnectionError("telegram caído")
        self.sent.append({"chat": chat_id, "text": text, "buttons": buttons or []})
        return str(100 + len(self.sent))

    def disable_buttons(self, chat_id, message_id):
        self.disabled.append(message_id)

    def texts(self):
        return [m["text"] for m in self.sent]


class BotEnv(Env):
    def __init__(self, tmp, *, analysis=True):
        super().__init__(tmp)
        self.tg = FakeTelegram()
        lookup = analysis if callable(analysis) else ((lambda cid: ANALYSIS) if analysis else None)
        self.outbox = tmp / "var" / "telegram_outbox.db"
        self.bot = self.new_bot(lookup)

    def new_bot(self, lookup=(lambda cid: ANALYSIS)):
        """Nueva instancia sobre la misma bandeja durable (simula un reinicio del bot)."""
        self.bot = TelegramBot(service=self.svc, transport=self.tg, owner_user_id=OWNER, chat_id=CHAT,
                               outbox_path=self.outbox, analysis_lookup=lookup)
        self.svc._transport = self.bot            # cableado del adaptador (FEAT-028 lo hará en producción)
        return self.bot

    def awaiting(self, p=None):
        oid = self.svc.submit(p or proposal())["operation_id"]
        self.bot.request_authorization(oid)
        ref = self.store.get(oid)["record"]["auth_request"]["authorization_reference"]
        return oid, ref

    def restart_states(self):
        """Nueva instancia sobre la misma base: vuelve a arrancar en modo seguro (REQ-G-038)."""
        self.states = RiskStateMachine(self.tmp / "var" / "state.db", owner_id=OWNER, audit_store=self.audit,
                                       clock=self.clock)
        self.svc.risk_states = self.states
        self.bot._states = self.states

    def force_cause(self, cause):
        s = self.states._copy()
        s["causes"] = sorted(set(s["causes"]) | {cause})
        self.states._commit(s, [])


def button(sender, op_id, ref, kind="A", chat=OWNER):
    return {"callback_query": {"from": {"id": sender}, "data": f"{kind}:{op_id}",
                               "message": {"message_id": ref, "chat": {"id": chat}}}}


def text(sender, t, chat=OWNER, date=...):
    date = int(NOW.timestamp()) if date is ... else date          # FEAT-038: las órdenes de riesgo exigen fecha vigente
    m = {"from": {"id": sender}, "chat": {"id": chat}, "text": t}
    if date is not None:
        m["date"] = date
    return {"message": m}


@pytest.fixture
def env(tmp_path):
    return BotEnv(tmp_path)


def payloads(env, mtype):
    return [json.loads(r[0])["payload"] for r in env.messages._db.execute(
        "SELECT message_json FROM audit_events WHERE message_type=? ORDER BY seq", (mtype,))]


def state(env, oid):
    return env.store.get(oid)["state"]


# ------------------------------------------------------------- AC-027-1 / TC-FLOW-003 / TC-AC-06
def test_request_shows_proposal_risk_strategy_analyst_and_disagreements(env):
    oid, ref = env.awaiting()
    msg = env.tg.sent[0]
    t = msg["text"]
    for needle in ("BTC/USDT LONG", "Entrada objetivo: 55000", "Stop: 54000", "S1 v1.0.0", "Cálculos de riesgo",
                   "Evaluación del Risk Analyst", "liquidez baja el fin de semana", "dato de empleo EE. UU.",
                   "la tendencia diaria continúa", "no es consenso", "Market alcista vs Macro riesgo alto",
                   "confianza media", "macro_analyst: calendario incompleto", "riesgo alto (confianza HIGH)",
                   "Vigencia hasta (UTC): 2026-12-03T12:30:00.000Z", f"/revoke {oid}"):
        assert needle in t, needle
    calcs = env.store.get(oid)["record"]["risk_approval"]["risk_calculations"]
    assert all(f"{k}: " in t for k in calcs)
    assert msg["buttons"] == [("Aprobar", f"A:{oid}"), ("Rechazar", f"R:{oid}"), ("Revocar", f"V:{oid}")]
    assert ref == "101" and msg["chat"] == CHAT


def test_missing_synthesis_is_shown_as_unavailable_not_consensus(tmp_path):
    env = BotEnv(tmp_path, analysis=lambda cid: {"risk_analysis": ANALYSIS["risk_analysis"]})
    oid, _ = env.awaiting()
    t = env.tg.sent[0]["text"]
    assert state(env, oid) == "AWAITING_AUTH"
    assert t.count("NO DISPONIBLE") == 1 and "no es consenso" in t


# ------------------------------------------------------------- DEC-041: sin Risk Analyst no hay solicitud
_BAD_RA = [None, {}, {"synthesis": ANALYSIS["synthesis"]}, {"risk_analysis": "texto"},
           {"risk_analysis": dict(ANALYSIS["risk_analysis"], hidden_risks=None)},
           {"risk_analysis": {k: v for k, v in ANALYSIS["risk_analysis"].items() if k != "challenged_assumptions"}},
           {"risk_analysis": dict(ANALYSIS["risk_analysis"], external_event_exposure=[1])}]


@pytest.mark.parametrize("lookup", [None] + [(lambda a: (lambda cid: a))(a) for a in _BAD_RA])
def test_missing_or_malformed_risk_analysis_blocks_request(tmp_path, lookup):
    env = BotEnv(tmp_path)
    env.new_bot(lookup)
    oid = env.svc.submit(proposal())["operation_id"]
    res = env.bot.request_authorization(oid)
    assert res["state"] == "INVALIDATED" and state(env, oid) == "INVALIDATED"
    assert "auth_request" not in env.store.get(oid)["record"]                     # nunca pasó a AWAITING_AUTH
    assert all(not m["buttons"] for m in env.tg.sent)                              # ninguna solicitud enviada
    assert "evaluación del Risk Analyst no disponible" in env.tg.texts()[-1]
    assert "MANUAL_REVIEW" not in env.states.states()
    last = payloads(env, "OPERATION_STATE_CHANGED")[-1]
    assert (last["previous_state"], last["new_state"]) == ("RISK_APPROVED", "INVALIDATED")
    assert last["reason"] == "evaluación del Risk Analyst no disponible"


def test_direct_service_call_without_risk_analysis_never_sends(tmp_path):
    """Defensa en profundidad: aunque se llame al servicio sin pasar por el bot, no hay envío."""
    env = BotEnv(tmp_path, analysis=False)
    oid = env.svc.submit(proposal())["operation_id"]
    assert env.svc.request_authorization(oid)["state"] == "INVALIDATED"
    assert env.tg.sent == []


# ------------------------------------------------------------- botones (AC-027-3)
def test_approve_button_authorizes_through_backend(env):
    oid, ref = env.awaiting()
    assert env.bot.handle_update(button(OWNER, oid, ref)) == {"effect": "APPROVE", "state": "AUTHORIZED"}
    assert state(env, oid) == "AUTHORIZED" and ref not in env.tg.disabled     # conserva Revocar
    assert env.store.get(oid)["record"]["human_authorization"]["authorization_reference"] == ref


def test_reject_button(env):
    oid, ref = env.awaiting()
    assert env.bot.handle_update(button(OWNER, oid, ref, "R"))["state"] == "AUTH_REJECTED"


def test_expired_button_has_no_effect(env):
    oid, ref = env.awaiting()
    env.clock.now = NOW + timedelta(minutes=31)
    res = env.bot.handle_update(button(OWNER, oid, ref))
    assert res["effect"] == "none" and state(env, oid) == "AUTH_EXPIRED"
    assert "human_authorization" not in env.store.get(oid)["record"] and ref in env.tg.disabled
    assert any("venció" in t for t in env.tg.texts())


def test_button_from_another_message_has_no_effect(env):
    oid, ref = env.awaiting()
    res = env.bot.handle_update(button(OWNER, oid, "999"))
    assert res["effect"] == "none" and state(env, oid) == "AWAITING_AUTH"
    assert "MANUAL_REVIEW" not in env.states.states()


def test_second_press_after_decision_has_no_effect(env):
    oid, ref = env.awaiting()
    env.bot.handle_update(button(OWNER, oid, ref))
    for kind in ("A", "R"):
        assert env.bot.handle_update(button(OWNER, oid, ref, kind))["effect"] == "none"
    assert state(env, oid) == "AUTHORIZED" and "MANUAL_REVIEW" not in env.states.states()


def test_unknown_button_and_operation(env):
    assert env.bot.handle_update(button(OWNER, "nope", "1"))["effect"] == "none"
    assert env.bot.handle_update({"callback_query": {"from": {"id": OWNER}, "data": "X:1"}})["effect"] == "none"


def test_revoke_command(env):
    oid, ref = env.awaiting()
    env.bot.handle_update(button(OWNER, oid, ref))
    assert env.bot.handle_update(text(OWNER, f"/revoke {oid}")) == {"effect": "REVOKE", "state": "INVALIDATED"}
    assert env.bot.handle_update(text(OWNER, f"/revoke {oid}"))["effect"] == "none"   # ya terminal


def test_expire_and_notify_disables_buttons(env):
    oid, ref = env.awaiting()
    env.clock.now = NOW + timedelta(minutes=31)
    assert env.bot.expire_and_notify() == [oid]
    assert state(env, oid) == "AUTH_EXPIRED" and ref in env.tg.disabled
    assert env.bot.handle_update(button(OWNER, oid, ref))["effect"] == "none"


def test_send_failure_invalidates_operation(env):
    env.tg.fail = True
    oid = env.svc.submit(proposal())["operation_id"]
    assert env.svc.request_authorization(oid)["state"] == "INVALIDATED"     # DEC-038 Q57


# ------------------------------------------------------------- AC-027-4 modo seguro y bloqueos
def test_safe_mode_exit_request_and_confirmation(env):
    env.restart_states()
    assert env.states.safe_mode and env.bot.request_safe_mode_exit()
    assert "/confirm_startup" in env.tg.texts()[-1]
    assert env.bot.handle_update(text(OWNER, "/confirm_startup")) == {"effect": "/confirm_startup"}
    assert not env.states.safe_mode and not env.bot.request_safe_mode_exit()


@pytest.mark.parametrize("cause,cmd", [("MANUAL_REVIEW", "/release_manual_review"),
                                       ("MONTHLY_DRAWDOWN_LOCK", "/release_drawdown")])
def test_lock_release_request_and_command(env, cause, cmd):
    env.force_cause(cause)
    assert cause in env.bot.request_lock_releases() and cmd in env.tg.texts()[-1]
    assert env.bot.handle_update(text(OWNER, cmd))["effect"] == cmd
    assert cause not in env.states.states()


def test_desync_release_needs_reconciliation_and_owner_confirmation(env):        # DEC-039
    env.states.activate_exchange_desync("sin respuesta")
    assert "EXCHANGE_DESYNC" in env.bot.request_lock_releases()
    env.bot.handle_update(text(OWNER, "/confirm_desync"))
    assert "EXCHANGE_DESYNC" in env.states.states()                     # falta la reconciliación
    env.states.record_desync_reconciliation(EVID)
    assert "EXCHANGE_DESYNC" not in env.states.states()


def test_loss_streak_four_steps_through_bot(env):
    env.force_cause("LOSS_STREAK_LOCK")
    for i, step in enumerate(LOSS_STREAK_STEPS):
        env.bot.request_lock_releases()
        assert f"/loss_step {step}" in env.tg.texts()[-1]
        assert env.bot.handle_update(text(OWNER, f"/loss_step {step}"))["effect"] == "/loss_step"
    assert "LOSS_STREAK_LOCK" not in env.states.states()


def test_out_of_order_step_rejected_by_backend(env):
    env.force_cause("LOSS_STREAK_LOCK")
    res = env.bot.handle_update(text(OWNER, f"/loss_step {LOSS_STREAK_STEPS[3]}"))
    assert res["effect"] == "none" and "LOSS_STREAK_LOCK" in env.states.states()


def test_release_of_inactive_lock_has_no_effect(env):
    assert env.bot.handle_update(text(OWNER, "/release_manual_review"))["effect"] == "none"


# ------------------------------------------------------------- avisos: límite mensual y cola (FEAT-024)
def _monthly_release(env):
    env.force_cause("MONTHLY_TRADE_LIMIT_LOCK")
    env.clock.now = NOW + timedelta(days=31)
    env.states.states()                                   # cambio de mes → liberación + aviso en cola
    assert env.states.pending_notifications()[-1]["type"] == "MONTHLY_TRADE_LIMIT_RELEASED"


def test_monthly_limit_release_notice_drains_queue(env):
    _monthly_release(env)
    assert env.bot.flush_notifications() == 1
    assert "Límite mensual de operaciones liberado" in env.tg.texts()[-1]
    assert env.states.pending_notifications() == []


def test_queue_kept_when_send_fails(env):
    _monthly_release(env)
    env.tg.fail = True
    assert env.bot.flush_notifications() == 0 and len(env.states.pending_notifications()) == 1
    env.tg.fail = False
    assert env.bot.flush_notifications() == 1 and env.states.pending_notifications() == []


def test_notifications_delivered_with_request_are_acked(env):
    env.states.on_authorization_send_failure("op-previa")
    env.awaiting()
    assert "op-previa" in env.tg.sent[-1]["text"] and env.states.pending_notifications() == []


def test_ack_invalid_rejected_and_unknown_id_ignored(env):
    from swingpilot.risk.states import RiskStateError
    for bad in (1, [1], [""], "x"):
        with pytest.raises(RiskStateError):
            env.states.ack_notifications(bad)
    env.states.on_authorization_send_failure("op-x")
    env.states.ack_notifications(["no-existe"])
    assert len(env.states.pending_notifications()) == 1


# ------------------------------------------------------------- AI_BUDGET_WARNING (deuda FEAT-006)
def test_budget_warning_recorded_and_sent(env):
    emit = budget_warning_notifier(env.messages, env.bot)
    emit("2026-12", 4.01)
    assert "AI_BUDGET_WARNING" in env.types()
    assert "AI_BUDGET_WARNING" in env.tg.texts()[-1] and "$4.01" in env.tg.texts()[-1]


def test_budget_warning_retried_after_send_failure(env):
    env.tg.fail = True
    budget_warning_notifier(env.messages, env.bot)("2026-12", 4.2)
    assert "AI_BUDGET_WARNING" in env.types() and env.tg.sent == []
    env.tg.fail = False
    assert env.bot.flush_notifications() == 1 and "AI_BUDGET_WARNING" in env.tg.texts()[-1]


# ------------------------------------------------------------- configuración
def test_bot_owner_must_match_backend(env):
    for owner in ("otro", ""):
        with pytest.raises(ValueError):
            TelegramBot(service=env.svc, transport=env.tg, owner_user_id=owner, chat_id=CHAT,
                        outbox_path=env.outbox)


def test_risk_state_machine_requires_owner(tmp_path):
    with pytest.raises(TypeError):
        RiskStateMachine(tmp_path / "s.db", audit_store=object(), clock=lambda: NOW)
    with pytest.raises(ValueError):
        RiskStateMachine(tmp_path / "s.db", audit_store=object(), clock=lambda: NOW, owner_id=" ")


def test_quantity_is_not_changed_by_bot(env):
    oid, ref = env.awaiting()
    env.bot.handle_update(button(OWNER, oid, ref))
    ha = env.store.get(oid)["record"]["human_authorization"]
    ra = env.store.get(oid)["record"]["risk_approval"]
    assert D(ha["max_quantity"]) == D(str(ra["authorized_quantity_max"]))


# ------------------------------------------------------------- GAP-1: bandeja durable
def test_outbox_survives_send_failure_and_restart(env):
    oid, ref = env.awaiting()
    env.tg.fail = True
    env.clock.now = NOW + timedelta(minutes=31)
    assert env.bot.expire_and_notify() == [oid]                                 # aviso REQ-G-039
    budget_warning_notifier(env.messages, env.bot)("2026-12", 4.2)             # copia AI_BUDGET_WARNING
    env.force_cause("MANUAL_REVIEW")
    env.bot.handle_update(text(OWNER, "/release_manual_review", date=int(env.clock.now.timestamp())))   # resultado de acción
    assert len(env.bot.pending_outbox()) == 3
    env.bot.close()
    env.tg.fail = False
    bot = env.new_bot()                                                         # reinicio
    assert len(bot.pending_outbox()) == 3
    assert bot.flush_notifications() == 3 and bot.pending_outbox() == []
    t = env.tg.texts()
    assert any("venció sin respuesta" in x for x in t) and any("AI_BUDGET_WARNING" in x for x in t)
    assert any("Hecho: liberar MANUAL_REVIEW" in x for x in t)
    assert bot.flush_notifications() == 0


def test_outbox_partial_flush_keeps_order(env):
    env.tg.fail = True
    env.bot.notify_budget_warning("2026-12", 4.1, 4.0, 5.0)
    env.bot.notify_budget_warning("2026-12", 4.3, 4.0, 5.0)
    env.tg.fail = False
    assert env.bot.flush_notifications() == 2
    assert "$4.10" in env.tg.texts()[0] and "$4.30" in env.tg.texts()[1]


# ------------------------------------------------------------- OBS-3: fallo de acuse ≠ fallo de envío
def test_ack_failure_after_send_is_not_send_failure(env, monkeypatch):
    env.states.on_authorization_send_failure("op-previa")

    def broken(ids):
        raise RuntimeError("disco lleno")
    monkeypatch.setattr(env.states, "ack_notifications", broken)
    oid, ref = env.awaiting()
    assert state(env, oid) == "AWAITING_AUTH" and ref == "101"
    assert len(env.states.pending_notifications()) == 1                       # sigue para re-entrega
    monkeypatch.undo()
    assert env.bot.flush_notifications() == 1 and env.states.pending_notifications() == []


def test_notice_added_after_send_is_not_acked(env):
    """Acuse por id: un aviso añadido tras construir la solicitud no se retira."""
    env.states.on_authorization_send_failure("op-1")
    orig = env.tg.send_message

    def send_and_queue(chat, text, buttons=None):
        ref = orig(chat, text, buttons)
        if buttons:
            env.states.on_authorization_send_failure("op-2")
        return ref
    env.tg.send_message = send_and_queue
    env.awaiting()
    assert [n["operation_id"] for n in env.states.pending_notifications()] == ["op-2"]


# ------------------------------------------------------------- OBS-4: avisos de vencimiento distintos
def test_expiry_wording_differs_for_authorized(env):
    oid, ref = env.awaiting()
    env.bot.handle_update(button(OWNER, oid, ref))
    env.clock.now = NOW + timedelta(minutes=31)
    assert env.bot.expire_and_notify() == [oid]
    assert state(env, oid) == "INVALIDATED" and ref in env.tg.disabled
    assert "autorización vencida sin ejecutarse" in env.tg.texts()[-1]
    assert "venció sin respuesta" not in env.tg.texts()[-1]


# ------------------------------------------------------------- OBS-6: botón Revocar
@pytest.mark.parametrize("approve_first", [False, True])
def test_revoke_button(env, approve_first):
    oid, ref = env.awaiting()
    if approve_first:
        env.bot.handle_update(button(OWNER, oid, ref))
    assert env.bot.handle_update(button(OWNER, oid, ref, "V")) == {"effect": "REVOKE", "state": "INVALIDATED"}
    assert ref in env.tg.disabled
    assert env.bot.handle_update(button(OWNER, oid, ref, "V"))["effect"] == "none"


def test_revoke_button_from_other_message_has_no_effect(env):
    oid, ref = env.awaiting()
    assert env.bot.handle_update(button(OWNER, oid, "999", "V"))["effect"] == "none"
    assert state(env, oid) == "AWAITING_AUTH"


def test_revoke_command_still_works(env):
    oid, _ = env.awaiting()
    assert env.bot.handle_update(text(OWNER, f"/revoke {oid}"))["state"] == "INVALIDATED"


def test_obs3_record_without_authorization_id_fails_closed(tmp_path):
    env = BotEnv(tmp_path)
    oid = env.svc.submit(proposal())["operation_id"]
    rec = env.store.get(oid)["record"]
    rec["risk_approval"].pop("authorization_id", None)
    env.store.get = lambda _oid, _g=env.store.get, _r=rec: dict(_g(_oid), record=_r)
    res = env.bot.request_authorization(oid)
    assert res["state"] == "INVALIDATED" and all(not m["buttons"] for m in env.tg.sent)


# ------------------------------------------------------------- FEAT-038 GAP-1: órdenes de riesgo repetidas o antiguas
STALE_REPLY = "comando anterior al arranque/bloqueo ignorado; reenvíalo"


def test_gap1_fresh_command_works_and_stale_cases_rejected(env):
    env.restart_states()
    now = int(env.clock.now.timestamp())
    assert env.states.safe_mode
    cases = {"antes del arranque": now - 5, "pasada la vigencia": now - 31 * 60, "sin fecha": None,
             "no entero": "123", "bool": True, "float": float(now), "futuro": now + 3600}
    for label, d in cases.items():
        msg = text(OWNER, "/confirm_startup", date=d)
        if d is not None:
            msg["message"]["date"] = d
        assert env.bot.handle_update(msg)["effect"] == "none", label
        assert env.states.safe_mode, label
    assert env.tg.texts().count(STALE_REPLY) == 1                     # un aviso por orden, sin spam
    assert env.bot.handle_update(text(OWNER, "/confirm_startup")) == {"effect": "/confirm_startup"}
    assert not env.states.safe_mode


def test_gap1_replayed_confirm_startup_after_restart_and_backlog(env):
    old = int(env.clock.now.timestamp())
    env.clock.now = NOW + timedelta(minutes=5)
    bot = env.new_bot()                                                # reinicio del bot en NOW+5
    env.restart_states()
    assert env.states.safe_mode
    assert bot.handle_update(text(OWNER, "/confirm_startup", date=old))["effect"] == "none"   # eco previo al arranque
    for cmd in ("/release_drawdown", "/release_manual_review", "/confirm_desync", "/loss_step 1"):
        assert bot.handle_update(text(OWNER, cmd, date=old))["effect"] == "none"              # backlog de primera ejecución
    assert env.states.safe_mode
    assert bot.handle_update(text(OWNER, "/confirm_startup", date=int(env.clock.now.timestamp())))["effect"] == "/confirm_startup"


def test_gap1_stale_command_is_audited_without_state_change(env):
    env.restart_states()
    before, n = env.states.states(), env.audit.count()
    env.bot.handle_update(text(OWNER, "/confirm_startup", date=0))
    assert env.states.states() == before and env.audit.count() == n + 1
    ev = env.audit.by_correlation("telegram-intake")[-1]
    assert ev["reason"] == "STALE_OWNER_COMMAND" and ev["inputs"]["command"] == "/confirm_startup"


def test_gap1_revoke_and_buttons_do_not_need_date(env):
    oid, ref = env.awaiting()
    r = env.bot.handle_update(text(OWNER, f"/revoke {oid}", date=None))
    assert r.get("reason") != "comando anterior al arranque o fuera de vigencia: ignorado"
    oid2, ref2 = env.awaiting(proposal())
    assert env.bot.handle_update(button(OWNER, oid2, ref2, "R"))["effect"] != "none"
