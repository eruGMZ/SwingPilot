"""FEAT-022 AC-022-6 — corrida REAL única del ciclo E1..E9 con LLM (DEC-035 §2). ESCRITO, NO EJECUTADO.

Requisitos de la corrida real (todos; si falta uno, se niega sin construir el cliente):
  1. QA del libro aprobada (DEC-035 §2: la corrida va «después de la QA del libro»).
  2. El propietario añade la línea exacta `AUTORIZA: CORRIDA-LLM <run_ref>` a un DEC-NNN*.md de docs/decisions.
     Cada run_ref se consume una sola vez en el libro.
  3. Invocación explícita:
       .venv/bin/python harness/verification/FEAT-022_corrida_real.py --run-ref <run_ref> --real
     Sin `--real`, el script se niega (nunca gasta por omisión).

Prueba en seco, MISMA RUTA (`run_ledger_gated_cycle`) con cliente falso; libro, AIBudget y auditoría en un
directorio temporal (no toca los reales ni consume la autorización real):
       .venv/bin/python harness/verification/FEAT-022_corrida_real.py --run-ref <run_ref> --dry-run \
           [--decisions-dir <dir con la línea AUTORIZA>] [--out <dir>]

Recuperación de una reserva huérfana (QA AC-022-6, O1). Si el proceso cae durante una corrida real, su reserva
queda abierta (sin CLOSE) y sigue contando contra el tope de USD 0.50. NUNCA se libera sola. Procedimiento:
  1. El propietario añade la línea exacta `AUTORIZA: LIBERAR-RESERVA <run_ref>` a un DEC-NNN*.md de docs/decisions
     (mismas reglas que la autorización de corrida: sin enlace simbólico, sin espacios alrededor, UTF-8).
  2. .venv/bin/python harness/verification/FEAT-022_corrida_real.py --run-ref <run_ref> --release-orphan
  Se niega mientras la reserva pueda estar viva: hasta RESERVE + ledger.ORPHAN_WINDOW_SECONDS (límite del ciclo
  300 s + timeout del cliente 60 s, el mismo CLIENT_TIMEOUT_SECONDS que usa este runner, + margen 60 s).
  La liberación es de un solo uso por run_ref: liquida la reserva contra las filas reales de `ai_usage`
  (var/ai_budget.db) DENTRO de esa ventana (nada de fuera se atribuye), cobra a su estimación cada intento
  PENDING sin liquidar (envío en curso al caer), añade la diferencia como CALL «RECOVERY» y escribe CLOSE.

Avisos: el aviso de USD 0.40 del libro se imprime en stderr y queda en el JSON de resultados (`ledger_warnings`).
El JSON de resultados incluye el `CycleReport` completo (`cycle_report`, con `snapshot_binding`).

Rutas reales:
  - Libro de corridas reales (AC-022-6):  var/llm_run_ledger.db
  - Presupuesto mensual (USD 5):           var/ai_budget.db
  - Auditoría (EventStore) de la corrida:   var/feat022_real_run_audit.db
  - Registro de experimentos y de modelos ML del ciclo (vacíos; los exige MLEngine):
                                            var/feat022_run_exps.jsonl, var/feat022_run_models.db
  - Registro de accesos a la snapshot:      var/access_logs/FEAT-022_corrida_real.jsonl (--dry-run: en el
                                            directorio temporal, nunca en var/)
  - Resultados:                             tests/integration/results/FEAT-022_real_<utc>.json
Datos: SNAP-0001, SOLO Train (cargador de desarrollo, par certificado EXP-0002/A; recorte a train_end).
Estrategia: piloto TF H4 (RESEARCH), configuración A (DEC-031): la primera vela H4 cerrada de Train desde
2023-01-01 (o `--at`) en que A emite un candidato. Mercado con 250 velas por temporalidad (calentamiento EMA200);
`bars_per_timeframe = 100` en el contexto del Market Analyst (peor caso: ver `worst_case_usd` en el resultado).
Modo RESEARCH. Modelos y effort sin cambios (AC-022-7); tope de salida de 8000 solo aquí (DEC-035 anexo p.1).
"""
import argparse
import dataclasses
import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests" / "integration"))

import snap0001_train as S  # noqa: E402

from swingpilot.ai.budget import AIBudget  # noqa: E402
from swingpilot.ai.provider import CLIENT_TIMEOUT_SECONDS  # noqa: E402
from swingpilot.ai.ledger import REPO_DECISIONS_DIR, LedgerRefused, LLMRunLedger, find_authorization  # noqa: E402
from swingpilot.audit import EventStore  # noqa: E402
from swingpilot.engines import MLEngine, RegimeEngine, StrategyEngine  # noqa: E402
from swingpilot.engines.cycle import run_ledger_gated_cycle  # noqa: E402
from swingpilot.market_data.candles import ms_to_iso  # noqa: E402
from swingpilot.ml import ModelRegistry  # noqa: E402
from swingpilot.research.experiments import ExperimentRegistry  # noqa: E402
from swingpilot.research.tf_h4 import TrendFollowingH4Strategy, build_config  # noqa: E402

VAR = ROOT / "var"
REAL_LEDGER = VAR / "llm_run_ledger.db"
REAL_BUDGET = VAR / "ai_budget.db"
REAL_AUDIT = VAR / "feat022_real_run_audit.db"
ACCESS_LOG = VAR / "access_logs" / "FEAT-022_corrida_real.jsonl"
RESULTS = ROOT / "tests" / "integration" / "results"
ENV = ROOT / ".env"
START_2023 = 1672531200000
N_MARKET, BARS_PER_TF = 250, 100


def pick_market(at_ms: int | None, access_log: Path = ACCESS_LOG):
    frames, sha, train_end = S.load_train(access_log)
    strat = TrendFollowingH4Strategy(build_config("A"))
    for t in S.h4_closes(frames, train_end, at_ms or START_2023):
        mk = S.market_at(frames, t, N_MARKET, sha)
        if mk is not None and strat.evaluate_entry(mk, None, None).proposal is not None:
            return mk, sha, train_end
    raise SystemExit("ninguna vela de Train con candidato TF_H4_A desde el instante pedido")


def fake_client():
    """Transporte sintético para --dry-run (mismas respuestas válidas que las pruebas)."""
    sys.path.insert(0, str(ROOT / "tests" / "unit"))
    from test_engines import synth_from_candidate
    from test_orchestrator import RoutingClient
    return RoutingClient(decision_synthesis=synth_from_candidate)


def real_client_and_vault():
    import anthropic
    from swingpilot.security import CredentialVault, startup_violations
    violations = startup_violations(ENV, "RESEARCH")
    if violations:
        raise SystemExit(f"arranque no seguro: {violations}")
    vault = CredentialVault.from_env_file(ENV)
    (key,) = vault.for_component("ai_provider").values()
    return (lambda: anthropic.Anthropic(api_key=key.reveal(), max_retries=0, timeout=CLIENT_TIMEOUT_SECONDS)), vault


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run-ref", required=True)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--real", action="store_true", help="corrida REAL con gasto (requiere la línea AUTORIZA)")
    mode.add_argument("--release-orphan", action="store_true",
                      help="libera la reserva huérfana de --run-ref (requiere AUTORIZA: LIBERAR-RESERVA)")
    mode.add_argument("--dry-run", action="store_true", help="misma ruta con cliente falso y estado temporal")
    ap.add_argument("--decisions-dir", type=Path, help="solo --dry-run: directorio con la línea AUTORIZA")
    ap.add_argument("--out", type=Path, help="solo --dry-run: directorio de resultados")
    ap.add_argument("--at", help="instante ISO desde el que buscar el candidato (por defecto 2023-01-01)")
    a = ap.parse_args(argv)
    if not a.dry_run and (a.decisions_dir or a.out):
        ap.error("--decisions-dir y --out solo valen con --dry-run")
    if a.release_orphan:
        return release_orphan(a.run_ref)
    decisions = a.decisions_dir if a.dry_run and a.decisions_dir else REPO_DECISIONS_DIR
    dec = find_authorization(a.run_ref, decisions)
    if dec is None:
        print(f"NEGADO: falta «AUTORIZA: CORRIDA-LLM {a.run_ref}» en {decisions}", file=sys.stderr)
        return 2
    at_ms = int(datetime.fromisoformat(a.at.replace("Z", "+00:00")).timestamp() * 1000) if a.at else None
    tmp = Path(tempfile.mkdtemp(prefix="feat022_dry_")) if a.dry_run else None
    mk, sha, train_end = pick_market(at_ms, tmp / "access_logs" / ACCESS_LOG.name if tmp else ACCESS_LOG)

    ledger_path, budget_path, audit_path = ((tmp / "ledger.db", tmp / "budget.db", tmp / "audit.db") if a.dry_run
                                            else (REAL_LEDGER, REAL_BUDGET, REAL_AUDIT))
    vault = None
    if a.dry_run:
        factory = fake_client
    else:
        factory, vault = real_client_and_vault()
    warnings: list[dict] = []

    def on_warning(committed_usd: float) -> None:
        warnings.append({"at_utc": datetime.now(timezone.utc).isoformat(), "committed_usd": committed_usd})
        print(f"AVISO: el libro de corridas reales alcanza USD {committed_usd:.6f} comprometidos "
              f"(aviso a USD 0.40, bloqueo a USD 0.50)", file=sys.stderr)

    ledger, budget = LLMRunLedger(ledger_path, on_warning=on_warning), AIBudget(budget_path)
    store = EventStore(audit_path, secret_check=vault.contains_secret if vault else None)
    exps = ExperimentRegistry((tmp or VAR) / "feat022_run_exps.jsonl", (tmp or VAR))
    spent_month_before = budget.spent_this_month()
    try:
        rep = run_ledger_gated_cycle(
            run_ref=a.run_ref, ledger=ledger, monthly_budget=budget, client_factory=factory,
            regime=RegimeEngine(), ml=MLEngine(ModelRegistry((tmp or VAR) / "feat022_run_models.db", exps)),
            strategy=StrategyEngine([TrendFollowingH4Strategy(build_config("A"))]), store=store, market=mk,
            mode="RESEARCH", bars_per_timeframe=BARS_PER_TF,
            leak_check=vault.contains_secret if vault else None, redact=vault.redact if vault else None,
            decisions_dir=decisions)
    except LedgerRefused as exc:
        print(f"NEGADO por el libro: {exc}", file=sys.stderr)
        return 3
    calls = [e for e in ledger.events() if e["kind"] == "CALL" and e["cycle_id"] == rep.correlation_id]
    out = {"mode": "DRY_RUN" if a.dry_run else "REAL", "run_ref": a.run_ref, "decision_file": dec,
           "executed_at_utc": datetime.now(timezone.utc).isoformat(), "outcome": rep.outcome,
           "correlation_id": rep.correlation_id, "snapshot_binding": rep.snapshot_binding,
           "train_end_exclusive": ms_to_iso(train_end), "server_time_utc": ms_to_iso(mk.server_time_ms),
           "strategy": "TF_H4_A (RESEARCH, DEC-031)", "bars_per_timeframe": BARS_PER_TF,
           "ledger": rep.ledger, "ledger_committed_usd_after": ledger.committed_usd(),
           "monthly_spent_usd_this_run": budget.spent_this_month() - spent_month_before,
           "cost_per_call": [{k: c[k] for k in ("agent", "model", "input_tokens", "output_tokens", "estimated")}
                             | {"cost_usd": c["amount_nano"] / 1e9} for c in calls],
           "models": {m["payload"].get("agent"): m["payload"].get("model_id") for m in rep.events
                      if m["payload"].get("agent")},
           "ledger_warnings": warnings,
           "cycle_report": dataclasses.asdict(rep),
           "events": rep.events}
    text = json.dumps(out, ensure_ascii=False, indent=1, default=str)
    if vault is not None and vault.contains_secret(text):
        raise SystemExit("la evidencia contiene un secreto: no se escribe")
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H%M%SZ")
    dest_dir = (a.out or tmp) if a.dry_run else RESULTS
    dest = Path(dest_dir) / f"FEAT-022_{'dryrun' if a.dry_run else 'real'}_{stamp}.json"
    dest.write_text(text + "\n", encoding="utf-8")
    for x in (store, ledger, budget):
        x.close()
    print(json.dumps({k: out[k] for k in ("mode", "outcome", "server_time_utc", "ledger", "models")}
                     | {"calls": len(calls), "results": str(dest)}, ensure_ascii=False, indent=1, default=str))
    return 0


def release_orphan(run_ref: str) -> int:
    """O1: única vía de recuperación de una reserva sin CLOSE; ver el docstring del módulo."""
    ledger, budget = LLMRunLedger(REAL_LEDGER), AIBudget(REAL_BUDGET)
    try:
        out = ledger.release_orphan(run_ref, budget, REPO_DECISIONS_DIR)
    except LedgerRefused as exc:
        print(f"NEGADO por el libro: {exc}", file=sys.stderr)
        return 3
    finally:
        ledger.close()
        budget.close()
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
