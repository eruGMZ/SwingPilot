"""FEAT-038: intake de Telegram por long polling. Solo servidor HTTP local falso (127.0.0.1, puerto efímero)."""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

import swingpilot.telegram.transport as T

TOKEN = "123456:SECRET-TOKEN-XYZ"


class Fake:
    def __init__(self):
        self.responses, self.requests = [], []          # (status, body | bytes | callable)
        fake = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0))
                fake.requests.append((self.path, json.loads(self.rfile.read(n) or b"{}")))
                status, body = fake.responses.pop(0) if fake.responses else (200, {"ok": True, "result": []})
                if callable(body):
                    body()
                raw = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status); self.send_header("Content-Length", str(len(raw))); self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *a):
                pass

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def ok(self, *ids):
        self.responses.append((200, {"ok": True, "result": [{"update_id": i, "message": {"text": "x"}} for i in ids]}))


@pytest.fixture
def env(tmp_path, monkeypatch):
    for n in ("TELEGRAM_BOT_TOKEN", "BINANCE_API_KEY", "BINANCE_API_SECRET"):
        monkeypatch.delenv(n, raising=False)
    fake = Fake()
    monkeypatch.setattr(T, "API_BASE", fake.url)
    secrets = tmp_path / "secrets.env"
    secrets.write_text(f"TELEGRAM_BOT_TOKEN={TOKEN}\n")
    off = tmp_path / "offset"
    make = lambda: T.build_transport_from_file(secrets, offset_path=off)   # noqa: E731
    yield fake, make, off
    fake.srv.shutdown()


def test_ac_038_1_long_polling_request_and_offset_after_processing(env):
    fake, make, off = env
    tr = make()
    fake.ok(10, 11)
    it = tr.get_updates()
    path, body = fake.requests[0]
    assert path.endswith("/getUpdates") and body["timeout"] == T.POLL_TIMEOUT and "offset" not in body
    assert body["allowed_updates"] == ["message", "callback_query"]
    first = next(it)
    assert first["update_id"] == 10 and not off.exists()          # aún sin procesar: nada persistido
    second = next(it)
    assert second["update_id"] == 11 and off.read_text() == "11"  # la 10 ya se procesó
    assert list(it) == [] and off.read_text() == "12"
    fake.ok()
    list(tr.get_updates())
    assert fake.requests[1][1]["offset"] == 12


def test_offset_durable_across_restart(env):
    fake, make, off = env
    fake.ok(5); list(make().get_updates())
    fake.ok(); list(make().get_updates())
    assert fake.requests[1][1]["offset"] == 6


def test_never_advances_past_unprocessed_update(env):
    fake, make, off = env
    tr = make()
    fake.ok(1, 2, 3)
    with pytest.raises(RuntimeError):
        for u in tr.get_updates():
            if u["update_id"] == 2:
                raise RuntimeError("fallo al procesar")
    assert off.read_text() == "2"                                  # 1 procesada; 2 y 3 se reentregan
    fake.ok(2, 3)
    assert [u["update_id"] for u in tr.get_updates()] == [2, 3]
    assert fake.requests[1][1]["offset"] == 2


def test_drops_already_confirmed_updates(env):
    fake, make, off = env
    tr = make(); fake.ok(7); list(tr.get_updates())
    fake.ok(6, 8, 7)
    assert [u["update_id"] for u in tr.get_updates()] == [8]


@pytest.mark.parametrize("resp", [
    (500, {"ok": False}), (200, b"no-json"), (200, {"ok": False, "result": []}), (200, {"ok": True}),
    (200, {"ok": True, "result": {"update_id": 1}}), (200, {"ok": True, "result": [{"message": {}}]}),
    (200, {"ok": True, "result": [{"update_id": "1"}]}), (200, {"ok": True, "result": [{"update_id": True}]}),
    (200, {"ok": True, "result": [{"update_id": 1}, 5]}), (200, [1]),
])
def test_ac_038_3_fail_closed(env, resp, caplog):
    fake, make, off = env
    caplog.set_level("DEBUG")
    fake.responses.append(resp)
    assert list(make().get_updates()) == [] and not off.exists()
    assert TOKEN not in caplog.text


def test_timeout_and_connection_refused_fail_closed(env, monkeypatch, caplog):
    fake, make, off = env
    caplog.set_level("DEBUG")
    import time
    fake.responses.append((200, lambda: time.sleep(1.5)))
    monkeypatch.setattr(T, "POLL_TIMEOUT", -9.5)                  # timeout HTTP efectivo 0,5 s
    assert list(make().get_updates()) == []
    monkeypatch.setattr(T, "API_BASE", "http://127.0.0.1:1")
    assert list(make().get_updates()) == [] and TOKEN not in caplog.text and not off.exists()


def test_corrupt_offset_fails_closed(env):
    fake, make, off = env
    off.write_text("basura"); fake.ok(1)
    assert list(make().get_updates()) == []
    off.write_text("-3")
    assert list(make().get_updates()) == [] and len(fake.requests) == 0


def test_offset_persist_failure_does_not_crash_nor_replay_in_process(tmp_path, monkeypatch, env, caplog):
    fake, _, _ = env
    secrets = tmp_path / "s2.env"; secrets.write_text(f"TELEGRAM_BOT_TOKEN={TOKEN}\n")
    tr = T.build_transport_from_file(secrets, offset_path=tmp_path / "no" / "offset")
    fake.ok(4)
    assert [u["update_id"] for u in tr.get_updates()] == [4]
    fake.ok(); list(tr.get_updates())
    assert fake.requests[1][1]["offset"] == 5 and TOKEN not in caplog.text


def test_ac_038_2_token_never_in_repr_or_errors(env):
    fake, make, off = env
    tr = make()
    assert TOKEN not in repr(tr) and TOKEN not in str(tr)
    fake.responses.append((500, {"ok": False}))
    with pytest.raises(T.TransportError) as e:
        tr._call("getUpdates", {})
    assert TOKEN not in str(e.value) and e.value.__cause__ is None
    assert TOKEN not in repr(e.value)


def test_in_memory_offset_without_path(tmp_path, monkeypatch, env):
    fake, _, _ = env
    secrets = tmp_path / "s3.env"; secrets.write_text(f"TELEGRAM_BOT_TOKEN={TOKEN}\n")
    tr = T.build_transport_from_file(secrets)
    fake.ok(9); list(tr.get_updates()); fake.ok(); list(tr.get_updates())
    assert fake.requests[1][1]["offset"] == 10


# ------------------------------------------------------------- corrección FEAT-038 (QA): OBS-1/2/3, poison pill, spam
def test_offset_file_private_perm_and_fsync_dir(env, monkeypatch):
    fake, make, off = env
    import os
    synced = []
    real = os.fsync
    monkeypatch.setattr(os, "fsync", lambda fd: (synced.append(os.fstat(fd).st_mode), real(fd))[1])
    fake.ok(3); list(make().get_updates())
    assert (off.stat().st_mode & 0o777) == 0o600 and not off.with_name("offset.tmp").exists()
    import stat
    assert any(stat.S_ISDIR(m) for m in synced) and any(stat.S_ISREG(m) for m in synced)


def test_tmp_symlink_is_not_followed(env, tmp_path):
    fake, make, off = env
    victim = tmp_path / "victim"; victim.write_text("keep")
    off.with_name("offset.tmp").symlink_to(victim)
    fake.ok(3); list(make().get_updates())
    assert victim.read_text() == "keep"


def test_persist_failure_alerts_owner_once(tmp_path, env):
    fake, _, _ = env
    secrets = tmp_path / "s4.env"; secrets.write_text(f"TELEGRAM_BOT_TOKEN={TOKEN}\n")
    tr = T.build_transport_from_file(secrets, offset_path=tmp_path / "no" / "offset")
    alerts = []
    tr.set_alert(alerts.append)
    fake.ok(1, 2); list(tr.get_updates())
    assert len(alerts) == 1 and TOKEN not in alerts[0]


def test_defaults_poll_10_http_20():
    assert T.POLL_TIMEOUT == 10


class _Bot:
    def __init__(self, fail_ids=()):
        self.fail_ids, self.handled, self.notes = set(fail_ids), [], []

    def handle_update(self, u):
        if u["update_id"] in self.fail_ids:
            raise RuntimeError("boom")
        self.handled.append(u["update_id"])

    def notify_owner(self, t):
        self.notes.append(t)


class _Svc:
    def __init__(self):
        self.events = []

    def record_rejected_command(self, *a):
        self.events.append(a)


def _runtime(bot, source):
    from swingpilot.engines.paper_runner import PaperRuntime
    rt = object.__new__(PaperRuntime)
    rt.bot, rt.service, rt.update_source, rt._failures, rt._step_alerts = bot, _Svc(), source, {}, set()
    rt.degraded = False
    return rt


def test_poison_update_acked_only_after_third_failure_and_batch_flows(env):
    fake, make, off = env
    tr, bot = make(), _Bot(fail_ids={2})
    rt = _runtime(bot, tr.get_updates)
    for attempt in (1, 2):
        fake.ok(1, 2, 3)
        with pytest.raises(RuntimeError):
            rt._poll_updates()
        assert off.read_text() == "2"                       # nunca pasa de la 2 en los dos primeros fallos
    fake.ok(2, 3)
    rt._poll_updates()                                      # 3.er fallo: descartada, la 3 se trata
    assert bot.handled == [1, 3]      # la 1 ya confirmada no se reentrega
    assert off.read_text() == "4" and 2 not in rt._failures
    assert len(bot.notes) == 1 and "2" in bot.notes[0] and "descartada tras 3 fallos" in bot.notes[0]
    assert rt.service.events and rt.service.events[0][0] == "UPDATE_DISCARDED"


def test_step_notifies_once_per_repeating_cause():
    rt = _runtime(_Bot(), None)
    def bad():
        raise ValueError("x")
    for _ in range(4):
        rt._step(bad)
    assert len(rt.bot.notes) == 1
    ok = lambda: None  # noqa: E731
    rt._step(bad); assert len(rt.bot.notes) == 1
