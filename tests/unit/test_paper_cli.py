"""FEAT-037 — CLI Paper (AC-037-1..3, 5). SINTÉTICO: sin red, sin Telegram ni LLM reales; el cableado real
(`_real_sources`, transporte real en uso) nunca se ejecuta: supervisor y construcción se inyectan."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from swingpilot.engines import paper_cli as C  # noqa: E402
from swingpilot.engines import paper_runner as R  # noqa: E402
from swingpilot.paper import account as A  # noqa: E402

TOKEN = "123456:SECRET-TOKEN-VALUE"


@pytest.fixture
def env(tmp_path, monkeypatch):
    for n in ("TELEGRAM_BOT_TOKEN", "BINANCE_API_KEY", "BINANCE_API_SECRET"):
        monkeypatch.delenv(n, raising=False)
    data = tmp_path / "data"
    data.mkdir()
    envf = tmp_path / ".env"
    envf.write_text(f"TELEGRAM_BOT_TOKEN={TOKEN}\n")
    calls = {"runtime": [], "supervise": 0, "sources": 0}

    def fake_build(**kw):
        calls["runtime"].append(kw)
        return Runtime("RUNTIME")

    def sup(factory, stop, **kw):
        calls["supervise"] += 1
        calls["factory_result"] = factory()
        return 0

    monkeypatch.setattr(R, "build_paper_runtime", fake_build)

    class Runtime(str):                       # runtime falso: igual a "RUNTIME", con exchange y close()
        exchange = "EXCHANGE"

        def close(self):
            pass

    monkeypatch.setattr(A, "ensure_paper_account", lambda *a: calls.setdefault("init", a))
    monkeypatch.setattr(R, "supervise", lambda *a, **k: pytest.fail("supervise real no debe usarse"))

    def sources():
        calls["sources"] += 1
        return "SOURCES"

    base = ["paper", "run", "--data-dir", str(data), "--owner-id", "42", "--chat-id", "42", "--env-file", str(envf)]
    run = lambda extra=(), **kw: C.main(base + list(extra), supervisor=sup, sources_builder=sources,
                                        clock=lambda: None, **kw)
    return run, calls, base, tmp_path


def test_ac_037_1_runs_paper_with_audit_store_and_reuses_runtime(env, capsys):
    run, calls, _, tmp = env
    assert run() == 0 and calls["supervise"] == 1 and calls["factory_result"] == "RUNTIME"
    kw = calls["runtime"][0]
    assert "run_mode" not in kw and "authorization_id" not in kw
    assert type(kw["audit_store"]).__name__ == "RiskAuditStore" and kw["evidence_provider"] is None
    assert kw["sources"] == "SOURCES" and kw["orchestrator"] is None and kw["decision_cycle"] is None


def test_ac_037_1_no_option_selects_live_research_or_fixtures(env, capsys):
    run, calls, *_ = env
    for opt in (["--run-mode", "LIVE"], ["--live"], ["--research"], ["--fixtures"], ["--authorization-id", "x"],
                ["--token", "abc"]):
        assert run(opt) == C.EXIT_ARGS
    assert calls["supervise"] == 0 and calls["runtime"] == []
    assert C.main(["live", "run"]) == C.EXIT_ARGS


def test_ac_037_1_runner_main_is_not_a_stub(env, monkeypatch):
    seen = {}
    monkeypatch.setattr(C, "main", lambda argv=None: seen.update(argv=argv) or 0)
    assert R.main(["paper", "run"]) == 0 and seen["argv"] == ["paper", "run"]
    assert (ROOT / "src/swingpilot/__main__.py").exists()


@pytest.mark.parametrize("bad", [["--data-dir", "relativo"], ["--owner-id", " "], ["--interval", "0"],
                                 ["--env-file", "/no/existe/.env"]])
def test_ac_037_3_invalid_args_exit_nonzero_without_starting_runtime(env, bad, capsys):
    run, calls, *_ = env
    assert run(bad) != 0                      # argparse: la última aparición prevalece
    assert calls["supervise"] == 0 and calls["runtime"] == [] and calls["sources"] == 0


@pytest.mark.parametrize("opt", ["--owner-id", "--chat-id"])
@pytest.mark.parametrize("val", ["", " ", "1.5", "1e3", "abc", "CAMBIAR_OWNER_ID", "CAMBIAR_CHAT_ID", "- 1", "--1", "12 "])
def test_non_integer_ids_exit_2_without_building(env, opt, val, capsys):
    run, calls, *_ = env
    assert run([opt, val]) == C.EXIT_ARGS == 2
    assert calls["supervise"] == 0 and calls["runtime"] == [] and calls["sources"] == 0
    assert val.strip() == "" or val not in capsys.readouterr().err


def test_negative_chat_id_is_accepted(env):
    run, calls, *_ = env
    assert run(["--chat-id", "-1001234567890"]) == 0 and calls["supervise"] == 1


def test_ac_037_3_missing_required_arg_exit_nonzero(env):
    _, calls, base, _ = env
    assert C.main(base[:-2]) == C.EXIT_ARGS and calls["supervise"] == 0


def test_ac_037_3_missing_token_fails_without_runtime_and_without_leak(env, capsys, tmp_path):
    run, calls, base, tmp = env
    (tmp / ".env").write_text("OTRA=x\n")
    assert run(transport_builder=C._real_transport) == C.EXIT_CONFIG
    assert calls["supervise"] == 0 and calls["runtime"] == []
    assert "token de Telegram no disponible" in capsys.readouterr().err


def test_ac_037_3_token_in_process_env_refused(env, monkeypatch):
    run, calls, *_ = env
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    assert run(transport_builder=C._real_transport) == C.EXIT_CONFIG and calls["supervise"] == 0


def test_ac_037_3_token_never_in_output_or_logs(env, capsys, caplog, monkeypatch):
    run, calls, *_ = env
    import swingpilot.telegram.transport as T
    monkeypatch.setattr(T, "build_transport_from_file", lambda p, offset_path=None: "TRANSPORTE")   # el real no se construye
    caplog.set_level("DEBUG")
    assert run(transport_builder=C._real_transport) == 0
    out = capsys.readouterr()
    assert TOKEN not in out.out + out.err + caplog.text and calls["runtime"][0]["transport"] == "TRANSPORTE"
    # fallo del supervisor: solo el nombre de la excepción
    def boom(*a, **k):
        raise RuntimeError(f"fuga {TOKEN}")
    assert C.main(["paper", "run", "--data-dir", str(env[3] / "data"), "--owner-id", "1", "--chat-id", "1",
                   "--env-file", str(env[3] / ".env")], supervisor=boom, sources_builder=lambda: 1,
                  transport_builder=C._real_transport) == C.EXIT_CONFIG
    out = capsys.readouterr()
    assert TOKEN not in out.out + out.err


def _provider_cfg(tmp, **over):
    cfg = {"registry_path": str(tmp / "reg.json"), "prereg_root": str(tmp / "prereg"),
           "manifest_dir": str(tmp / "man"), "decisions_dir": str(tmp / "dec"), "selection_inputs": {"EXP-1": str(tmp / "sel.json")}}
    cfg.update(over)
    f = tmp / "ev.json"
    f.write_text(json.dumps(cfg))
    return f


def test_ac_037_2_valid_config_builds_provider(env):
    _, _, _, tmp = env
    p = C.load_evidence_provider(str(_provider_cfg(tmp)))
    assert p is not None and p.manifest_dir == tmp / "man" and p.selection_inputs["EXP-1"] == tmp / "sel.json"


def test_ac_037_2_missing_unreadable_or_invalid_config_gives_none(env, tmp_path):
    _, _, _, tmp = env
    bad_rel = _provider_cfg(tmp, manifest_dir="rel/man")
    bad_sel = _provider_cfg(tmp, selection_inputs={"E": "rel.json"})
    bad_key = tmp / "k.json"; bad_key.write_text('{"x": 1}')
    junk = tmp / "j.json"; junk.write_text("no json")
    no_dec = _provider_cfg(tmp); cfg = json.loads(no_dec.read_text()); del cfg["decisions_dir"]
    no_dec.write_text(json.dumps(cfg))                               # D-1: decisions_dir obligatorio, sin fallback
    assert C.load_evidence_provider(str(no_dec)) is None
    bad_dec = _provider_cfg(tmp, decisions_dir="rel/dec")
    for p in (None, "", str(bad_dec), str(tmp / "no-existe.json"), str(bad_rel), str(bad_sel), str(bad_key), str(junk), str(tmp)):
        assert C.load_evidence_provider(p) is None


def test_ac_037_2_invalid_config_still_starts_with_et10_undeterminable(env):
    run, calls, _, tmp = env
    assert run(["--evidence-config", str(tmp / "nope.json")]) == 0
    assert calls["runtime"][0]["evidence_provider"] is None     # StrategyEngine: ET-10 UNDETERMINABLE


def test_ac_037_2_provider_reaches_runtime_only_with_a_decision_cycle(env):
    run, calls, _, tmp = env
    cycle = object()
    assert run(["--evidence-config", str(_provider_cfg(tmp))], decision_cycle=cycle) == 0
    assert calls["runtime"][0]["decision_cycle"] is cycle and calls["runtime"][0]["evidence_provider"] is not None


def test_ac_037_3_cli_never_reads_env_for_config(env, monkeypatch):
    run, calls, *_ = env
    monkeypatch.setenv("SWINGPILOT_EVIDENCE_CONFIG", "/x.json")
    monkeypatch.setenv("SWINGPILOT_DATA_DIR", "/x")
    assert run() == 0 and calls["runtime"][0]["evidence_provider"] is None
    assert "os.environ" not in Path(C.__file__).read_text() and "getenv" not in Path(C.__file__).read_text()


def test_factory_pure_failures_do_not_leak(tmp_path, monkeypatch):
    from swingpilot.telegram.transport import TransportConfigError, build_transport_from_file as f
    for n in ("TELEGRAM_BOT_TOKEN", "BINANCE_API_KEY", "BINANCE_API_SECRET"):
        monkeypatch.delenv(n, raising=False)
    with pytest.raises(TransportConfigError) as e1:
        f(tmp_path / "no-existe")
    sin = tmp_path / "s"; sin.write_text("OTRA=x\n")
    with pytest.raises(TransportConfigError) as e2:
        f(sin)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)          # token en el entorno: se rechaza antes de leer nada
    con = tmp_path / "c"; con.write_text(f"TELEGRAM_BOT_TOKEN={TOKEN}\n")
    with pytest.raises(TransportConfigError) as e3:
        f(con)
    for e in (e1, e2, e3):
        assert TOKEN not in str(e.value) and TOKEN not in repr(e.value) and e.value.__cause__ is None
        assert e.value.__suppress_context__ or e.value.__context__ is None


@pytest.mark.parametrize("val", ["inf", "-inf", "nan", "0", "-1"])
def test_obs3_non_finite_interval_rejected(env, val):
    run, calls, *_ = env
    assert run(["--interval", val]) == C.EXIT_ARGS and calls["supervise"] == 0 and calls["runtime"] == []


def test_obs5_relative_evidence_config_rejected(env):
    run, calls, *_ = env
    assert run(["--evidence-config", "rel/ev.json"]) == C.EXIT_ARGS and calls["supervise"] == 0


def test_obs4_help_exits_zero_without_invalid_message(capsys):
    assert C.main(["paper", "run", "--help"]) == 0
    assert "inválidos" not in capsys.readouterr().err
    assert C.main(["--help"]) == 0 and C.main(["paper", "run", "--nope"]) == C.EXIT_ARGS


def test_obs7_sources_builder_failure_is_handled_without_traceback(env, capsys):
    run, calls, *_ = env
    def boom():
        raise RuntimeError(f"fuga {TOKEN}")
    assert C.main(["paper", "run", "--data-dir", str(env[3] / "data"), "--owner-id", "1", "--chat-id", "1",
                   "--env-file", str(env[3] / ".env")], supervisor=lambda *a, **k: 0, sources_builder=boom,
                  transport_builder=lambda p, o: "T") == C.EXIT_CONFIG
    err = capsys.readouterr().err
    assert "RuntimeError" in err and TOKEN not in err and "Traceback" not in err and calls["runtime"] == []


def test_cli_passes_offset_path_to_transport_builder(env):
    run, calls, *_ = env
    seen = []
    run(transport_builder=lambda p, o: seen.append((p, o)) or "T")
    assert len(seen) == 1 and seen[0][1].name == "telegram_offset" and seen[0][1].parent.name == "data"
