"""FEAT-036 PARTE B (segunda mitad) — AC-036-2 (enlace por authorization_id, EvidenceProvider) y AC-036-3
(re-ejecución de SINTÉTICO con la cuenta PaperAccountProvider y el SimulatedExchange reales).
Pruebas NUEVAS en paralelo; no se toca ninguna aserción original. Sin red, sin LLM real, sin Telegram real."""
import datetime
import sys
import uuid
from datetime import datetime as dt, timezone
from decimal import Decimal as D
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests" / "integration"))

from swingpilot.audit import EventStore  # noqa: E402
from swingpilot.audit.event_store import RiskAuditStore  # noqa: E402
from swingpilot.contracts import new_message  # noqa: E402
from swingpilot.engines import paper_runner as R  # noqa: E402
from swingpilot.paper.market import Filters, Quote  # noqa: E402
from swingpilot.telegram.bot import analysis_from_store  # noqa: E402

import test_feat028_cycle as F28  # noqa: E402
from test_feat028_cycle import env  # noqa: E402,F401  (fixture reutilizada)

OWNER = "owner-36"
T0 = dt(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
C1 = "11111111-1111-4111-8111-111111111111"
ANALYSIS = {"risk_analysis": F28.RISK_ANALYST_BODY, "synthesis": None}


# ======================================================================= AC-036-2: enlace por authorization_id
def _chain(store, cid, aid):
    ra = new_message(source="risk_manager", destination="risk_analyst", message_type="RISK_APPROVED",
                     data_timestamp_utc=F28.TS, timeframe="H4", correlation_id=cid, status="COMPLETED",
                     payload={"authorization_id": aid, "correlation_id": cid, "result": "RISK_APPROVED"})
    store.append(ra)
    an = new_message(source="risk_analyst", destination="decision_synthesis",
                     message_type="RISK_ANALYSIS_COMPLETED", data_timestamp_utc=F28.TS, timeframe="H4",
                     correlation_id=cid, status="COMPLETED", causation_id=ra["message_id"],
                     payload=dict(F28.RISK_ANALYST_BODY))
    store.append(an)


def test_binding_lookup_matching_authorization_id(tmp_path):
    st = EventStore(tmp_path / "m.db")
    _chain(st, C1, "auth-1")
    assert analysis_from_store(st)(C1, "auth-1")["risk_analysis"]["status"] == "COMPLETED"


def test_binding_lookup_mismatch_fails_closed(tmp_path):
    st = EventStore(tmp_path / "m.db")
    _chain(st, C1, "auth-1")
    assert analysis_from_store(st)(C1, "auth-OTHER") is None


def test_binding_lookup_without_authorization_id_is_backward_compatible(tmp_path):
    st = EventStore(tmp_path / "m.db")
    _chain(st, C1, "auth-1")
    assert analysis_from_store(st)(C1) is not None
    assert analysis_from_store(st)(C1, None) is not None


def test_binding_older_approval_does_not_validate_newer_operation(tmp_path):
    st = EventStore(tmp_path / "m.db")
    _chain(st, C1, "auth-OLD")
    _chain(st, C1, "auth-NEW")
    lk = analysis_from_store(st)
    assert lk(C1, "auth-NEW") is not None and lk(C1, "auth-OLD") is None


def test_binding_bot_passes_authorization_id_and_invalidates_on_mismatch(tmp_path):
    """Con la autorización correcta el bot solicita (y pasa authorization_id en ambas consultas);
    con un análisis ligado a OTRA autorización, INVALIDATED RA_UNAVAILABLE."""
    e = F28.FullEnv(tmp_path, llm_script={"risk_analyst": F28.RISK_ANALYST_BODY})
    op, p, ra_msg = e.submit_and_risk_approve()
    e.run_risk_analyst(ra_msg, p)
    aid = op["record"]["risk_approval"]["authorization_id"]
    good, seen = analysis_from_store(e.messages), []

    def spy(cid, authorization_id=None):
        seen.append(authorization_id)
        return good(cid, authorization_id)
    e.bot._analysis = spy
    assert e.bot.request_authorization(op["operation_id"])["state"] == "AWAITING_AUTH"
    assert seen and set(seen) == {aid}

    (tmp_path / "b").mkdir()
    e2 = F28.FullEnv(tmp_path / "b", llm_script={"risk_analyst": F28.RISK_ANALYST_BODY})
    op2, p2, ra2 = e2.submit_and_risk_approve()
    e2.run_risk_analyst(ra2, p2)
    lk2 = analysis_from_store(e2.messages)
    e2.bot._analysis = lambda cid, authorization_id=None: lk2(cid, "otra-autorizacion")
    assert e2.bot.request_authorization(op2["operation_id"])["state"] == "INVALIDATED"


def test_binding_one_arg_lookup_still_works(tmp_path):
    e = F28.FullEnv(tmp_path)
    op, p, ra = e.submit_and_risk_approve()
    e.bot._analysis = lambda cid: ANALYSIS
    assert e.bot.request_authorization(op["operation_id"])["state"] == "AWAITING_AUTH"


# ======================================================================= AC-036-2: EvidenceProvider por parámetro
class _Sources:
    price = D("55000")

    def __init__(self, clock): self._c = clock
    def price_btc_usdt(self): return Quote(self.price, self._c())
    def fx_usdt_mxn(self): return Quote(D("20"), self._c())
    def fx_usdt_mxn_at(self, when): return Quote(D("20"), when)
    def instrument_filters(self): return Filters(D("0.00001"), D("0.00001"), D("5"), self._c())
    def closed_candles(self, since): return []


class _Tr:
    def __init__(self): self.sent, self.updates = [], []
    def get_updates(self):
        out, self.updates = self.updates, []
        return out
    def send_message(self, chat, text, buttons=None):
        self.sent.append(text); return str(len(self.sent))
    def disable_buttons(self, chat, ref): pass


class _Clock:
    def __init__(self): self.now = T0
    def __call__(self): return self.now


def _runtime(tmp, clock, sources, tr, **kw):
    return R.build_paper_runtime(
        data_dir=tmp / "data", owner_id=OWNER, chat_id=OWNER, clock=clock, sources=sources, transport=tr,
        audit_store=RiskAuditStore(tmp / "audit.db"), message_store=EventStore(tmp / "messages.db"),
        orchestrator=None, analysis_lookup=lambda cid, aid=None: ANALYSIS, **kw)


def test_evidence_provider_is_passed_to_strategy_engine(tmp_path):
    from types import SimpleNamespace as NS
    marker = object()
    cyc = NS(strategy=NS(strategies=[], evidence_provider=None))
    ck = _Clock()
    rt = _runtime(tmp_path, ck, _Sources(ck), _Tr(), decision_cycle=cyc, evidence_provider=marker)
    try:
        assert cyc.strategy.evidence_provider is marker
    finally:
        rt.close()


def test_evidence_provider_without_decision_cycle_is_rejected(tmp_path):
    ck = _Clock()
    with pytest.raises(ValueError):
        _runtime(tmp_path, ck, _Sources(ck), _Tr(), evidence_provider=object())
    # el candado no queda tomado tras el fallo
    rt = _runtime(tmp_path, ck, _Sources(ck), _Tr())
    rt.close()


# ======================================================================= AC-036-3: FEAT-028 con cuenta real
class _RealProv:
    """Sustituye a `_Prov` de FEAT-028 (mismo constructor): PaperAccountProvider REAL sobre un SimulatedExchange
    REAL. Para fuentes distintas de PAPER_LEDGER (p. ej. «BINANCE», prueba de modo incorrecto) conserva el doble."""
    n = 0
    base = None

    def __new__(cls, source, clock=None):
        if source != "PAPER_LEDGER":
            return F28._ORIG_PROV(source, clock=clock)
        from swingpilot.paper.account import PaperAccountProvider, initialize_paper_account
        from swingpilot.paper.exchange import SimulatedExchange
        clock = clock or (lambda: F28.NOW)
        cls.n += 1
        d = cls.base / f"real{cls.n}"
        d.mkdir()
        market = _Sources(clock)
        audit = RiskAuditStore(d / "audit.db")
        ex = SimulatedExchange(d / "paper_exchange.db", market=market, run_mode="PAPER", clock=clock)
        initialize_paper_account(ex, market, audit, clock)
        return PaperAccountProvider(ex, market, audit, clock)


F28._ORIG_PROV = F28._Prov
_SKIP = {"test_build_production_rejects_other_risk_states", "test_startup_guard"}      # parametrizadas (sin cuenta)
_NAMES = [n for n in dir(F28) if n.startswith("test_") and n not in _SKIP]


@pytest.mark.parametrize("name", _NAMES)
def test_feat028_case_with_real_paper_account(name, request, monkeypatch, tmp_path_factory):
    """Re-ejecuta el caso ORIGINAL (misma función, mismas aserciones) con `_Prov` → PaperAccountProvider real."""
    import inspect
    _RealProv.base = tmp_path_factory.mktemp("realacct")
    _RealProv.n = 0
    monkeypatch.setattr(F28, "_Prov", _RealProv)
    fn = getattr(F28, name)
    args = [request.getfixturevalue(a) for a in inspect.signature(fn).parameters]
    fn(*args)


def test_real_provider_substitution_is_effective(monkeypatch, tmp_path_factory, env):
    """Control: la sustitución produce un PaperAccountProvider real (no el doble) para PAPER_LEDGER."""
    from swingpilot.paper.account import PaperAccountProvider
    _RealProv.base, _RealProv.n = tmp_path_factory.mktemp("ctl"), 0
    prov = _RealProv("PAPER_LEDGER", clock=lambda: F28.NOW)
    assert isinstance(prov, PaperAccountProvider) and prov.get_account_state().cash_usdt == D("150")
    assert not isinstance(_RealProv("BINANCE"), PaperAccountProvider)


# ======================================================================= AC-036-3: TC-RM con motor real
def _cb(data, ref):
    return {"callback_query": {"from": {"id": OWNER}, "data": data,
                               "message": {"message_id": ref, "chat": {"id": OWNER}}}}


def _msg(text):
    return {"message": {"from": {"id": OWNER}, "chat": {"id": OWNER}, "text": text, "date": int(T0.timestamp())}}


class Real:
    """Runtime Paper REAL (SimulatedExchange, PaperAccountProvider, RiskManager, EntryEngine, ProtectionEngine,
    ExitEngine, RiskStateMachine, OperationStore); sólo el mercado, el reloj y el transporte son dobles."""

    def __init__(self, tmp):
        self.ck, self.tr = _Clock(), _Tr()
        self.src = _Sources(self.ck)
        self.src.price = D("55000")
        self.rt = _runtime(tmp, self.ck, self.src, self.tr)
        from swingpilot.paper.account import initialize_paper_account
        initialize_paper_account(self.rt.exchange, self.src, RiskAuditStore(tmp / "audit.db"), self.ck)   # 150 USDT
        self.rt.states.start_paper(D("20"))                      # referencia mensual 3000 MXN
        self.rt.start()
        self.tr.updates.append(_msg("/confirm_startup"))
        self.rt.run_once()
        assert not self.rt.states.safe_mode

    def proposal(self, **kw):
        p = F28._proposal(**kw)
        p.setdefault("entry_zone", {"min": 54500.0, "max": 55500.0})
        return p

    def submit(self, p=None):
        return self.rt.service.submit(p or self.proposal())

    def open_position(self, p=None):
        """submit → solicitud → /approve → entrada simulada. Devuelve operation_id (POSITION_OPEN)."""
        op = self.submit(p)
        assert op["state"] == "RISK_APPROVED", op["record"]["risk_rejection"]["reasons"]
        oid = op["operation_id"]
        self.rt.bot.request_authorization(oid)
        ref = self.rt.service.store.get(oid)["record"]["auth_request"]["authorization_reference"]
        self.tr.updates.append(_cb(f"A:{oid}", ref))
        self.rt.run_once()
        assert self.rt.service.store.get(oid)["state"] == "POSITION_OPEN", str({k: v for k, v in self.rt.service.store.get(oid)["record"].items() if k not in ("proposal", "risk_approval", "auth_request", "human_authorization")}) + self.tr.sent[-1]
        return oid

    def run(self, minutes=3, n=1):
        for _ in range(n):
            self.ck.now += datetime.timedelta(minutes=minutes)
            self.rt.run_once()

    def close_manual(self, oid, price):
        """Salida manual por Telegram (/exit + confirmación) a `price`; rellena el simulador real."""
        self.src.price = D(price)
        self.tr.updates.append(_msg(f"/exit {oid}"))
        self.rt.run_once()
        self.tr.updates.append(_cb(f"X:{oid}", str(len(self.tr.sent))))
        for _ in range(4):
            self.run()
            if self.rt.service.store.get(oid)["state"] == "CLOSED":
                break
        self.src.price = D("55000")
        return self.rt.service.store.get(oid)["state"]

    def close(self):
        self.rt.close()


@pytest.fixture
def real(tmp_path):
    r = Real(tmp_path)
    yield r
    r.close()


def _reasons(op):
    return " | ".join(r["description"] for r in op["record"]["risk_rejection"]["reasons"])


def _why(op):
    """(verificación que rechaza, invariante, descripción) del primer motivo del RiskManager."""
    (r,) = op["record"]["risk_rejection"]["reasons"]
    return int(r["description"].split(":")[0].split()[1]), r["invariant"], r["description"]


EXPECT_09 = (8, "INV-002")


def _dd(r):
    """Drawdown mensual (%) esperado a partir de los saldos reales del libro de Paper y el mercado."""
    base = r.rt.states.monthly_baseline_mxn()
    return (base - _equity_mxn(r)) / base * 100


def _equity_mxn(r):
    b = r.rt.exchange.balances()
    return (b.usdt_free + b.btc_total * r.src.price) * D("20")


# Cada prueba declara su clasificación. COMPLETO = ninguna fuente sustituida por un doble de datos: cuenta
# (PaperAccountProvider), exchange (SimulatedExchange), motores de entrada/protección/salida, almacén de
# operaciones, RiskStateMachine y RiskManager reales. Dobles que permanecen en TODAS: precio/FX/velas públicas,
# reloj y transporte de Telegram (no son fuentes del criterio de REQ-G-030).

def test_tc_rm_01_real_equity_from_paper_balances_and_positions(real):
    """COMPLETO. Equity = saldos + posición reales del libro de Paper (antes, con posición abierta y tras cerrar)."""
    oid = real.open_position()
    eq0 = real.rt.service.store.get(oid)["record"]["risk_approval"]["risk_calculations"]["equity_at_evaluation"]
    assert eq0 == 150.0                                                # 3000 MXN / 20, saldo real inicial
    b = real.rt.exchange.balances()
    assert b.btc_total > 0 and b.usdt_free < D("150")
    assert real.rt.exits.update_equity() == _dd(real)                  # saldos + posición abiertos, a mercado
    real.src.price = D("54000")
    assert real.rt.exits.update_equity() == _dd(real) > 0              # sigue el mercado
    real.src.price = D("55000")
    assert real.close_manual(oid, "54200") == "CLOSED"
    again = real.submit()
    eq = again["record"]["risk_approval"]["risk_calculations"]["equity_at_evaluation"]
    assert abs(D(str(eq)) - real.rt.exchange.balances().usdt_free) < D("0.0001")      # sin posición: solo efectivo


def test_tc_rm_05_real_open_position_blocks_second_position(real):
    """COMPLETO. Posición real POSITION_OPEN (INV-003): la segunda propuesta se rechaza en la verificación 7."""
    oid = real.open_position()
    assert real.rt.service.store.get(oid)["state"] == "POSITION_OPEN"
    second = real.submit()
    assert second["state"] == "RISK_REJECTED" and "INV-003" in str(second["record"]["risk_rejection"]), _reasons(second)


def test_tc_rm_07_real_open_position_rejects_averaging_down(real):
    """COMPLETO. Con la posición real abierta, una propuesta a menor precio (promediar a la baja) y la
    repetición de la propuesta se rechazan."""
    oid = real.open_position()
    real.src.price = D("54000")
    down = real.submit(real.proposal(entry_price_target=54000.0, stop_loss_price=53000.0,
                                     entry_zone={"min": 53500.0, "max": 54500.0}))
    assert down["state"] == "RISK_REJECTED", _reasons(down)
    assert _why(down)[:2] == (7, "INV-003"), _why(down)                # la posición abierta (no otra causa)
    dup = real.rt.service.store.get(oid)["record"]["proposal"]
    again = real.submit(dict(dup))
    assert again["state"] == "RISK_REJECTED", _reasons(again)
    assert _why(again)[:2] == (7, "INV-003"), _why(again)             # la 7 precede a la 13 (duplicidad)


def test_tc_rm_08_real_drawdown_includes_unrealized_and_realized(real):
    """COMPLETO. El drawdown del equity real incluye la pérdida no realizada (posición a mercado) y la realizada."""
    base = real.rt.states.monthly_baseline_mxn()
    assert base == D("3000")
    oid = real.open_position()
    real.src.price = D("54000")                                         # no realizada
    assert real.rt.exits.update_equity() == _dd(real) > 0
    assert "MONTHLY_DRAWDOWN_LOCK" not in real.rt.states.states()       # ~1.2 % < 5 %: sin bloqueo
    real.src.price = D("55000")
    assert real.close_manual(oid, "54200") == "CLOSED"                  # realizada
    assert real.rt.exchange.balances().btc_total == 0 and real.rt.exchange.balances().usdt_free < D("150")
    assert real.rt.exits.update_equity() == _dd(real) > 0 and _dd(real) < 5


def test_tc_rm_09_real_unrealized_loss_activates_monthly_lock_at_5_percent(real):
    """COMPLETO. Una caída real de mercado con la posición abierta lleva el equity real por debajo del 95 % de la
    referencia congelada: MONTHLY_DRAWDOWN_LOCK; el cambio de equity no lo libera; tras cerrar la posición, una
    entrada nueva se rechaza por INV-002 (sin posición abierta: no es la verificación 7)."""
    oid = real.open_position()
    real.src.price = D("50000")
    assert real.rt.exits.update_equity() == _dd(real) >= 5
    assert "MONTHLY_DRAWDOWN_LOCK" in real.rt.states.states()
    real.src.price = D("55000")
    real.rt.exits.update_equity()
    assert "MONTHLY_DRAWDOWN_LOCK" in real.rt.states.states()            # solo la autorización humana lo libera
    assert real.rt.service.store.get(oid)["state"] == "POSITION_OPEN"
    assert real.close_manual(oid, "50000") == "CLOSED"                  # pérdida realizada; ya no hay posición
    assert not real.rt.service.store.in_states(("POSITION_OPEN", "ENTRY_FILLED", "EXIT_PENDING"))
    assert "MONTHLY_DRAWDOWN_LOCK" in real.rt.states.states()
    blocked = real.submit()
    assert blocked["state"] == "RISK_REJECTED", blocked["state"]
    check, inv, desc = _why(blocked)
    assert (check, inv) == EXPECT_09, (check, inv, desc)


def test_tc_rm_10_real_three_losing_closes_activate_loss_streak_lock(real):
    """COMPLETO. Tres cierres reales con pérdida neta (tras comisiones) consecutivos → LOSS_STREAK_LOCK."""
    for k in range(3):
        assert "LOSS_STREAK_LOCK" not in real.rt.states.states()
        oid = real.open_position()
        assert real.close_manual(oid, "54200") == "CLOSED"
    assert "LOSS_STREAK_LOCK" in real.rt.states.states()
    blocked = real.submit()
    assert blocked["state"] == "RISK_REJECTED"
    check, inv, desc = _why(blocked)
    assert check == 11 and "LOSS_STREAK_LOCK" in desc, (check, inv, desc)


def _exchange_stop(real):
    (o,) = [o for o in real.rt.exchange.open_orders() if o.order_type == "STOP_LOSS"]
    return o


def test_tc_rm_12_real_stop_never_widens_initial_risk(real):
    """COMPLETO. Por la ruta real de la solicitud `ProtectionEngine.adjust_stop`: ampliar el riesgo (bajar el stop)
    se rechaza (INV-009) y la ORDEN del exchange simulado no cambia; igual no cambia nada; estrechar (subirlo) se
    aplica y reemplaza la orden de stop del exchange."""
    oid = real.open_position()
    before = _exchange_stop(real)
    assert before.level_price == D("54000") and real.rt.exchange.balances().btc_locked > 0   # stop real inicial
    assert real.rt.protection.adjust_stop(oid, D("53000")) is False                        # amplía
    assert _exchange_stop(real) == before                                                  # orden intacta
    assert D(real.rt.service.store.protection(oid)[1]) == D("54000")
    assert real.rt.protection.adjust_stop(oid, D("54000")) is False                        # igual: sin efecto
    assert _exchange_stop(real) == before
    assert real.rt.protection.adjust_stop(oid, D("54500")) is True                         # estrecha
    after = _exchange_stop(real)
    assert after.level_price == D("54500") and after.client_order_id != before.client_order_id
    assert D(real.rt.service.store.protection(oid)[1]) == D("54500")
    assert real.rt.protection.adjust_stop(oid, D("54200")) is False                        # volver a ampliar: rechazado
    assert _exchange_stop(real) == after


def test_tc_rm_13_real_eight_completed_operations_block_the_ninth(real):
    """COMPLETO. Ocho operaciones reales completadas en el mes (ganadoras: sin racha) → la novena, rechazada (verificación 9)."""
    for _ in range(8):
        oid = real.open_position()
        assert real.close_manual(oid, "56500") == "CLOSED"
    assert real.rt.states.monthly_trade_count() == 8
    ninth = real.submit()
    assert ninth["state"] == "RISK_REJECTED", _reasons(ninth)
    (reason,) = ninth["record"]["risk_rejection"]["reasons"]
    assert _why(ninth)[:2] == (9, "INV-010"), _why(ninth)
    assert reason["values"] == {"limit": 8, "actual": 8}, reason["values"]


def test_check_7_and_check_13_treat_pre_execution_states_as_documented(real):
    """Verificación 7 (INV-003) cuenta solo estados de operación activa (AUTHORIZED…EXIT_PENDING); la 13 (duplicidad)
    cuenta además RISK_APPROVED y AWAITING_AUTH. Una propuesta idéntica solo vuelve a aprobarse cuando la anterior
    es inactiva (terminal)."""
    svc, store = real.rt.service, real.rt.service.store
    first = real.submit()
    assert first["state"] == "RISK_APPROVED" and store.has_open_position_or_pending_entry() is False   # 7: no activa
    dup = real.submit(dict(first["record"]["proposal"], proposal_id=str(uuid.uuid4())))
    assert dup["state"] == "RISK_REJECTED" and _why(dup)[:2] == (13, "INV-003")                        # 13: RISK_APPROVED
    real.rt.bot.request_authorization(first["operation_id"])
    assert store.get(first["operation_id"])["state"] == "AWAITING_AUTH"
    assert store.has_open_position_or_pending_entry() is False
    dup = real.submit(dict(first["record"]["proposal"], proposal_id=str(uuid.uuid4())))
    assert dup["state"] == "RISK_REJECTED" and _why(dup)[:2] == (13, "INV-003")                        # 13: AWAITING_AUTH
    ref = store.get(first["operation_id"])["record"]["auth_request"]["authorization_reference"]
    real.tr.updates.append(_cb(f"R:{first['operation_id']}", ref))                                     # rechazo humano
    real.rt.run_once()
    assert store.get(first["operation_id"])["state"] == "AUTH_REJECTED"
    again = real.submit(dict(first["record"]["proposal"], proposal_id=str(uuid.uuid4())))
    assert again["state"] == "RISK_APPROVED", _reasons(again)                                          # ya inactiva


# ======================================================================= AC-036-2: firma del analysis_lookup
def _def_kwonly(cid, *, authorization_id=None): return ("kw", cid, authorization_id)
def _def_varkw(cid, **kw): return ("kw", cid, kw.get("authorization_id"))
def _def_positional(cid, authorization_id=None): return ("pos", cid, authorization_id)
def _def_varargs(cid, *a): return ("pos", cid, a[0] if a else None)
def _def_other_kwonly(cid, *, other=None): return ("one", cid, None)


@pytest.mark.parametrize("fn,expected", [
    (_def_kwonly, ("kw", "c", "A1")), (_def_varkw, ("kw", "c", "A1")),
    (_def_positional, ("pos", "c", "A1")), (_def_varargs, ("pos", "c", "A1")),
    (lambda cid: ("one", cid, None), ("one", "c", None)), (_def_other_kwonly, ("one", "c", None))])
def test_bot_lookup_delivers_authorization_id_for_every_signature(tmp_path, fn, expected):
    """El bot entrega authorization_id también a firmas solo-por-nombre y **kwargs (antes se descartaba en silencio)."""
    ck = _Clock()
    rt = _runtime(tmp_path, ck, _Sources(ck), _Tr())
    try:
        rt.bot._analysis = fn
        assert rt.bot._lookup("c", "A1") == expected
        assert rt.bot._lookup("c") == (fn("c") if fn is not _def_other_kwonly else ("one", "c", None))
    finally:
        rt.close()


def test_build_paper_runtime_defaults_lookup_to_store_binding(tmp_path):
    from swingpilot.telegram.bot import _accepts_authorization_id
    ck = _Clock()
    messages = EventStore(tmp_path / "messages.db")
    rt = R.build_paper_runtime(
        data_dir=tmp_path / "data", owner_id=OWNER, chat_id=OWNER, clock=ck, sources=_Sources(ck), transport=_Tr(),
        audit_store=RiskAuditStore(tmp_path / "audit.db"), message_store=messages, orchestrator=None)
    try:
        assert rt.bot._analysis is not None and _accepts_authorization_id(rt.bot._analysis)
        _chain(messages, C1, "auth-1")                                  # el predeterminado consulta ESE almacén
        assert rt.bot._lookup(C1, "auth-1")["risk_analysis"]["status"] == "COMPLETED"
        assert rt.bot._lookup(C1, "auth-OTRA") is None                  # ligado a la aprobación: falla cerrado
    finally:
        rt.close()


@pytest.mark.parametrize("bad", [lambda cid: ANALYSIS, lambda: ANALYSIS])
def test_build_paper_runtime_rejects_lookup_that_cannot_take_authorization_id(tmp_path, bad):
    ck = _Clock()
    with pytest.raises(ValueError):
        R.build_paper_runtime(
            data_dir=tmp_path / "data", owner_id=OWNER, chat_id=OWNER, clock=ck, sources=_Sources(ck), transport=_Tr(),
            audit_store=RiskAuditStore(tmp_path / "audit.db"), message_store=EventStore(tmp_path / "messages.db"),
            orchestrator=None, analysis_lookup=bad)
    _runtime(tmp_path, ck, _Sources(ck), _Tr()).close()                 # nada quedó tomado (candado libre)


@pytest.mark.parametrize("ok", [_def_kwonly, _def_varkw, _def_positional, _def_varargs])
def test_build_paper_runtime_accepts_every_binding_signature(tmp_path, ok):
    ck = _Clock()
    rt = R.build_paper_runtime(
        data_dir=tmp_path / "data", owner_id=OWNER, chat_id=OWNER, clock=ck, sources=_Sources(ck), transport=_Tr(),
        audit_store=RiskAuditStore(tmp_path / "audit.db"), message_store=EventStore(tmp_path / "messages.db"),
        orchestrator=None, analysis_lookup=ok)
    rt.close()
