"""FEAT-027 AC-027-2/5 — TC-SEC-007 (remitente no autorizado), TC-SEC-006 completo (token de Telegram),
identidad del propietario en el RiskStateMachine (obligación FEAT-024) y transporte real fuera de
toda ruta predeterminada (DEC-038 Q51). Sin red: el cliente HTTP solo se inspecciona; su ruta de
error se ejercita con `open_no_redirect` sustituido o contra servidores locales, nunca contra la Bot API."""
import ast
import json
import logging
import pickle
import re
import sys
import traceback
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests" / "unit"))

from swingpilot.audit import EventStore  # noqa: E402
from swingpilot.risk.states import LOSS_STREAK_STEPS, RiskOwnerMismatch  # noqa: E402
from swingpilot.security.credentials import CredentialVault, Secret  # noqa: E402
from swingpilot.telegram import HttpTelegramTransport, TelegramBot, TransportError  # noqa: E402
from swingpilot.telegram import transport as TT  # noqa: E402
from local_http import REDIRECT_CODES, no_proxy_env, redirect_to, serve  # noqa: E402, F401
from test_operations import OWNER  # noqa: E402
from test_telegram_bot import CHAT, BotEnv, button, text  # noqa: E402

INTRUDER = "999000111"
FAKE_TOKEN = "123456789:AAFakeTokenForTestsOnly_xxxxxxxxxxxxx"     # no es un token real


@pytest.fixture
def env(tmp_path):
    return BotEnv(tmp_path)


def unauthorized(env):
    return [json.loads(r[0])["payload"] for r in env.messages._db.execute(
        "SELECT message_json FROM audit_events WHERE message_type='UNAUTHORIZED_APPROVAL_ATTEMPT' ORDER BY seq")]


# ------------------------------------------------------------- TC-SEC-007
@pytest.mark.parametrize("kind,expected_action", [("A", "APPROVE"), ("R", "REJECT")])
def test_tc_sec_007_button_from_other_sender_has_no_effect(env, kind, expected_action):
    oid, ref = env.awaiting()
    res = env.bot.handle_update(button(INTRUDER, oid, ref, kind))
    assert res == {"effect": "none", "reason": "UNAUTHORIZED_APPROVAL_ATTEMPT"}
    assert env.store.get(oid)["state"] == "AWAITING_AUTH" and ref not in env.tg.disabled
    ev = unauthorized(env)
    assert ev == [{"operation_id": oid, "action": expected_action, "sender_id": INTRUDER}]
    human = [e for e in env.audit.by_operation(oid) if e["event_type"] == "HUMAN_AUTHORIZATION"]
    assert human[-1]["reason"] == "UNAUTHORIZED_APPROVAL_ATTEMPT" and human[-1]["decision"] == "REJECTED"
    # el propietario sigue pudiendo aprobar con el mismo botón
    assert env.bot.handle_update(button(OWNER, oid, ref))["state"] == "AUTHORIZED"


def test_tc_sec_007_revoke_from_other_sender(env):
    oid, ref = env.awaiting()
    env.bot.handle_update(button(OWNER, oid, ref))
    assert env.bot.handle_update(text(INTRUDER, f"/revoke {oid}"))["reason"] == "UNAUTHORIZED_APPROVAL_ATTEMPT"
    assert env.store.get(oid)["state"] == "AUTHORIZED"


@pytest.mark.parametrize("cmd", ["/confirm_startup", "/release_manual_review", "/release_drawdown",
                                 "/confirm_desync", f"/loss_step {LOSS_STREAK_STEPS[0]}", "hola"])
def test_tc_sec_007_risk_commands_from_other_sender(env, cmd):
    env.restart_states()
    for c in ("MANUAL_REVIEW", "MONTHLY_DRAWDOWN_LOCK", "LOSS_STREAK_LOCK"):
        env.force_cause(c)
    env.states.activate_exchange_desync("x")
    before = (env.states.safe_mode, env.states.states(), env.states.loss_streak_next_step())
    assert env.bot.handle_update(text(INTRUDER, cmd))["reason"] == "UNAUTHORIZED_APPROVAL_ATTEMPT"
    assert (env.states.safe_mode, env.states.states(), env.states.loss_streak_next_step()) == before
    assert unauthorized(env)[-1]["sender_id"] == INTRUDER


def test_sender_id_is_compared_exactly(env):
    """Un id con el mismo prefijo, vacío o numérico distinto no es el propietario."""
    oid, ref = env.awaiting()
    for s in (OWNER + "0", "", None, OWNER.upper()):
        upd = button(s, oid, ref)
        if s is None:
            upd["callback_query"]["from"] = {}
        assert env.bot.handle_update(upd)["effect"] == "none"
    assert env.store.get(oid)["state"] == "AWAITING_AUTH"


# ------------------------------------------------------------- obligación FEAT-024: identidad en el RiskStateMachine
@pytest.mark.parametrize("call", [
    lambda sm: sm.confirm_startup(INTRUDER),
    lambda sm: sm.release_manual_review(INTRUDER),
    lambda sm: sm.release_monthly_drawdown_lock(INTRUDER),
    lambda sm: sm.confirm_desync_release(INTRUDER),
    lambda sm: sm.record_loss_streak_step(LOSS_STREAK_STEPS[0], INTRUDER),
])
def test_risk_state_machine_rejects_other_owner(env, call):
    env.restart_states()
    for c in ("MANUAL_REVIEW", "MONTHLY_DRAWDOWN_LOCK", "LOSS_STREAK_LOCK"):
        env.force_cause(c)
    env.states.activate_exchange_desync("x")
    before = (env.states.safe_mode, env.states.states(), env.states.loss_streak_next_step(),
              dict(env.states._s["desync_release"]))
    with pytest.raises(RiskOwnerMismatch):
        call(env.states)
    assert (env.states.safe_mode, env.states.states(), env.states.loss_streak_next_step(),
            dict(env.states._s["desync_release"])) == before


# ------------------------------------------------------------- TC-SEC-006: token
def test_tc_sec_006_token_only_as_secret_and_never_in_repr():
    with pytest.raises(TypeError):
        HttpTelegramTransport(FAKE_TOKEN)                            # texto plano rechazado
    vault = CredentialVault({"TELEGRAM_BOT_TOKEN": FAKE_TOKEN})
    t = HttpTelegramTransport.from_vault(vault)
    assert FAKE_TOKEN not in repr(t) and FAKE_TOKEN not in str(t)
    with pytest.raises(TypeError):
        pickle.dumps(t)
    assert not hasattr(t, "__dict__")                                 # __slots__: sin vars() accidental


@pytest.mark.parametrize("exc", [urllib.error.URLError("fallo hacia https://api.telegram.org/bot" + FAKE_TOKEN),
                                 urllib.error.HTTPError("https://api.telegram.org/bot" + FAKE_TOKEN + "/x", 401,
                                                        "Unauthorized " + FAKE_TOKEN, {}, None),
                                 ValueError(FAKE_TOKEN)])
def test_tc_sec_006_transport_errors_never_carry_token(monkeypatch, exc):
    """`open_no_redirect` sustituido: no hay red. La excepción no lleva el token en texto, causa ni contexto."""
    def boom(*a, **k):
        raise exc
    monkeypatch.setattr(TT, "open_no_redirect", boom)
    t = HttpTelegramTransport(Secret(FAKE_TOKEN))
    with pytest.raises(TransportError) as e:
        t.send_message(CHAT, "x")
    err = e.value
    assert FAKE_TOKEN not in str(err) and FAKE_TOKEN not in repr(err)
    assert err.__cause__ is None and err.__context__ is None


def test_tc_sec_006_token_absent_from_events_and_logs(tmp_path):
    """Flujo completo con el token cargado en el almacén de credenciales: no aparece en ningún
    registro generado (bases de mensajes, auditoría, estado, operaciones)."""
    vault = CredentialVault({"TELEGRAM_BOT_TOKEN": FAKE_TOKEN})
    env = BotEnv(tmp_path)
    env.messages = EventStore(tmp_path / "guarded.db", secret_check=vault.contains_secret)
    env.svc._messages = env.messages
    oid, ref = env.awaiting()
    env.bot.handle_update(button(INTRUDER, oid, ref))
    env.bot.handle_update(button(OWNER, oid, ref))
    env.bot.handle_update(text(OWNER, f"/revoke {oid}"))
    for f in tmp_path.rglob("*.db"):
        assert FAKE_TOKEN.encode() not in f.read_bytes(), f
    assert all(FAKE_TOKEN not in m["text"] for m in env.tg.sent)


_TOKEN_RE = re.compile(r"\b\d{6,12}:[A-Za-z0-9_-]{30,}\b")


def test_tc_sec_006_no_token_literal_in_source():
    hits = [str(f.relative_to(ROOT)) for f in (ROOT / "src").rglob("*.py") if _TOKEN_RE.search(f.read_text())]
    assert hits == []


# ------------------------------------------------------------- AC-027-5: el transporte real no está en ninguna ruta
def test_real_transport_not_constructed_in_any_default_path():
    offenders = []
    for f in (ROOT / "src").rglob("*.py"):
        if f.name == "transport.py" and f.parent.name == "telegram":
            continue
        for node in ast.walk(ast.parse(f.read_text())):
            name = None
            if isinstance(node, ast.Name):
                name = node.id
            elif isinstance(node, ast.Attribute):
                name = node.attr
            if name == "HttpTelegramTransport" or (isinstance(node, ast.ImportFrom) and
                                                   any(a.name == "HttpTelegramTransport" for a in node.names)):
                offenders.append(f"{f.relative_to(ROOT)}:{node.lineno}")
    # __init__.py lo reexporta (import, no construcción); ninguna otra referencia en src/
    assert all(o.startswith("src/swingpilot/telegram/__init__.py") for o in offenders), offenders
    bootstrap = (ROOT / "src" / "swingpilot" / "bootstrap.py").read_text()
    assert "telegram" not in bootstrap.replace("telegram_bot", "")


def test_tests_use_only_fake_transport():
    for f in (ROOT / "tests").rglob("*.py"):
        if f.resolve() == Path(__file__).resolve():
            continue
        assert "HttpTelegramTransport" not in f.read_text(), f


def test_bot_has_no_token_access(env):
    assert not any(isinstance(v, Secret) for v in vars(env.bot).values())
    assert repr(env.bot) == f"TelegramBot(chat={CHAT})"
    assert TelegramBot.__init__.__code__.co_varnames.count("token") == 0


# ------------------------------------------------------------- GAP-2: actualizaciones sin remitente o no tratadas
@pytest.mark.parametrize("kind", ["edited_message", "channel_post", "edited_channel_post"])
def test_unhandled_update_kinds_ignored_without_event(env, kind):
    oid, ref = env.awaiting()
    env.bot.handle_update(button(OWNER, oid, ref))
    for sender in (OWNER, INTRUDER):
        upd = {kind: text(sender, f"/revoke {oid}")["message"]}
        assert env.bot.handle_update(upd)["effect"] == "none"
    assert env.store.get(oid)["state"] == "AUTHORIZED" and unauthorized(env) == []


def test_my_chat_member_and_garbage_ignored_without_event(env):
    for upd in ({"my_chat_member": {"from": {"id": INTRUDER}, "chat": {"id": INTRUDER}}}, {}, {"message": None},
                {"message": {"text": "/confirm_startup"}}, {"message": {"from": None, "text": "/x"}},
                {"callback_query": {"from": {}, "data": "A:x"}}, {"callback_query": {"data": "X:zzz"}}):
        assert env.bot.handle_update(upd)["effect"] == "none"
    assert unauthorized(env) == []


# ------------------------------------------------------------- GAP-3: remitente antes de interpretar
@pytest.mark.parametrize("data", ["X:zzz", "", "garbage", "A:", "V:no-existe"])
def test_intruder_with_malformed_callback_gets_one_security_event(env, data):
    upd = {"callback_query": {"from": {"id": INTRUDER}, "data": data, "message": {"message_id": "1"}}}
    assert env.bot.handle_update(upd) == {"effect": "none", "reason": "UNAUTHORIZED_APPROVAL_ATTEMPT"}
    ev = unauthorized(env)
    assert len(ev) == 1 and ev[0]["sender_id"] == INTRUDER


def test_intruder_revoke_button_has_no_effect(env):
    oid, ref = env.awaiting()
    assert env.bot.handle_update(button(INTRUDER, oid, ref, "V"))["reason"] == "UNAUTHORIZED_APPROVAL_ATTEMPT"
    assert env.store.get(oid)["state"] == "AWAITING_AUTH"
    assert unauthorized(env) == [{"operation_id": oid, "action": "REVOKE", "sender_id": INTRUDER}]


# ------------------------------------------------------------- OBS-5: solo chat privado del propietario
def test_owner_outside_private_chat_has_no_effect(env):
    oid, ref = env.awaiting()
    for chat in ("-100123", INTRUDER, None):
        assert env.bot.handle_update(button(OWNER, oid, ref, chat=chat))["effect"] == "none"
        assert env.bot.handle_update(text(OWNER, f"/revoke {oid}", chat=chat))["effect"] == "none"
    assert env.store.get(oid)["state"] == "AWAITING_AUTH" and unauthorized(env) == []


# ------------------------------------------------------------- OBS-2: token fuera de las variables locales
def _token_in_traceback(tb) -> bool:
    while tb is not None:
        if any(FAKE_TOKEN in repr(v) for v in tb.tb_frame.f_locals.values()):
            return True
        tb = tb.tb_next
    return False


def test_tc_sec_006_type_error_in_urlopen(monkeypatch):
    def boom(req, timeout):
        raise TypeError(req.full_url)
    monkeypatch.setattr(TT, "open_no_redirect", boom)
    with pytest.raises(TransportError) as e:
        HttpTelegramTransport(Secret(FAKE_TOKEN)).send_message(CHAT, "x")
    assert FAKE_TOKEN not in repr(e.value) and not _token_in_traceback(e.value.__traceback__)
    assert e.value.__cause__ is None and e.value.__context__ is None


def test_tc_sec_006_unserializable_body_before_url(monkeypatch):
    monkeypatch.setattr(TT, "open_no_redirect", lambda *a, **k: pytest.fail("no debe llamarse"))
    with pytest.raises(TypeError) as e:
        HttpTelegramTransport(Secret(FAKE_TOKEN))._call("sendMessage", {"x": object()})
    assert not _token_in_traceback(e.value.__traceback__)


class _Escape(BaseException):
    pass


@pytest.mark.parametrize("exc", [_Escape("fuga " + FAKE_TOKEN), KeyboardInterrupt(), SystemExit(3)])
def test_tc_sec_006_base_exception_in_urlopen(monkeypatch, exc):
    def boom(req, timeout):
        raise exc
    monkeypatch.setattr(TT, "open_no_redirect", boom)
    with pytest.raises(type(exc)) as e:
        HttpTelegramTransport(Secret(FAKE_TOKEN)).send_message(CHAT, "x")
    err = e.value
    assert err is not exc and FAKE_TOKEN not in repr(err) and FAKE_TOKEN not in str(err)
    assert err.__cause__ is None and err.__context__ is None
    assert not _token_in_traceback(err.__traceback__.tb_next)       # sin el marco de la prueba (contiene `exc`)
    if isinstance(exc, SystemExit):
        assert err.code == 3


# ------------------------------------------------------------- FEAT-043: ninguna redirección se sigue
_CALLS = {"sendMessage": lambda t: t.send_message(CHAT, "x"),
          "editMessageReplyMarkup": lambda t: t.disable_buttons(CHAT, "1"),
          "getUpdates": lambda t: t._call("getUpdates", {})}


# Solo 301/302/303 discriminan el rechazo: la stdlib no redirige un POST con 307/308, así que esos
# casos pasan aunque no exista el rechazo (se conservan como cobertura del contrato).
@pytest.mark.parametrize("code", REDIRECT_CODES)
@pytest.mark.parametrize("method", _CALLS)
def test_ac_043_2_redirect_is_rejected_without_leaking_token(monkeypatch, caplog, method, code):
    caplog.set_level(logging.DEBUG)
    ok = (200, {}, b'{"ok": true, "result": {"message_id": 1}}')
    with serve(ok) as target, serve(redirect_to(code, target.url + "/bot" + FAKE_TOKEN)) as origin:
        monkeypatch.setattr(TT, "API_BASE", origin.url)
        t = HttpTelegramTransport(Secret(FAKE_TOKEN))
        with pytest.raises(TransportError) as e:
            _CALLS[method](t)
    assert len(origin.requests) == 1 and target.requests == []
    err = e.value
    assert str(err) == f"Telegram {method}: HTTP {code}"
    assert err.__cause__ is None and err.__context__ is None
    assert not _token_in_traceback(err.__traceback__.tb_next)
    rendered = "".join(traceback.format_exception(err)) + repr(err) + repr(t) + caplog.text
    assert FAKE_TOKEN not in rendered


@pytest.mark.parametrize("code", REDIRECT_CODES)  # 307/308 no discriminan (POST), ver arriba
def test_ac_043_2_intake_redirect_yields_nothing_and_keeps_offset(monkeypatch, caplog, tmp_path, code):
    caplog.set_level(logging.DEBUG)
    offset = tmp_path / "offset"
    offset.write_text("7")
    ok = (200, {}, b'{"ok": true, "result": [{"update_id": 9}]}')
    with serve(ok) as target, serve(redirect_to(code, target.url + "/bot" + FAKE_TOKEN)) as origin:
        monkeypatch.setattr(TT, "API_BASE", origin.url)
        t = HttpTelegramTransport(Secret(FAKE_TOKEN), offset_path=offset)
        assert list(t.get_updates()) == []
    assert len(origin.requests) == 1 and target.requests == [] and offset.read_text() == "7"
    assert "TransportError" in caplog.text and FAKE_TOKEN not in caplog.text


@pytest.mark.parametrize("response,message", [
    ((200, {}, b'{"ok": true, "result": {"message_id": 5}}'), None),
    ((401, {}, b"{}"), "HTTP 401"),
    ((502, {}, b"{}"), "HTTP 502")])
def test_ac_043_4_other_statuses_unchanged(monkeypatch, response, message):
    with serve(response) as origin:
        monkeypatch.setattr(TT, "API_BASE", origin.url)
        t = HttpTelegramTransport(Secret(FAKE_TOKEN))
        if message is None:
            assert t.send_message(CHAT, "x") == "5"
        else:
            with pytest.raises(TransportError, match=message):
                t.send_message(CHAT, "x")
    assert len(origin.requests) == 1


def test_ac_043_4_timeout_unchanged(monkeypatch):
    with serve((200, {}, b"{}"), delay=1.0) as origin:
        monkeypatch.setattr(TT, "API_BASE", origin.url)
        with pytest.raises(TransportError, match="TimeoutError"):
            HttpTelegramTransport(Secret(FAKE_TOKEN), timeout=0.2).send_message(CHAT, "x")
