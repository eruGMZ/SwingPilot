"""CLI Paper (FEAT-037; AC-037-1..3): `python -m swingpilot paper run`.

run_mode fijo PAPER, `audit_store` obligatorio; reutiliza `build_paper_runtime` y `supervise`. Ninguna opción elige
Live, RESEARCH ni fixtures. El `authorization_id` NO es argumento (es por aprobación de riesgo). La configuración
solo viene de argumentos y archivos explícitos, nunca de variables de entorno. Argumentos inválidos o configuración
insuficiente → salida no cero ANTES de construir el runtime. El token (`Secret`) nunca se imprime ni se registra.
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import re
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

_log = logging.getLogger(__name__)
EXIT_OK, EXIT_ARGS, EXIT_CONFIG = 0, 2, 3


class CliConfigError(Exception):
    """Configuración insuficiente. El mensaje nunca contiene secretos."""


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m swingpilot", exit_on_error=False)
    sub = p.add_subparsers(dest="group", required=True).add_parser("paper").add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run", help="proceso Paper continuo (run_mode fijo PAPER)")
    run.add_argument("--data-dir", required=True, help="directorio absoluto de almacenes (candado, estado, exchange)")
    run.add_argument("--owner-id", required=True)
    run.add_argument("--chat-id", required=True)
    run.add_argument("--env-file", required=True, help="ruta absoluta del archivo de secretos con el token de Telegram")
    run.add_argument("--evidence-config", default=None, help="JSON con rutas absolutas del EvidenceProvider")
    run.add_argument("--interval", type=float, default=30.0)
    return p


def load_evidence_provider(path: str | None):
    """Proveedor desde JSON o None (→ ET-10 UNDETERMINABLE). Ausente/ilegible/inválido → None; jamás un valor por defecto."""
    if not path:
        return None
    try:
        from swingpilot.research.experiments import ExperimentRegistry
        from swingpilot.research.operational_eligibility import EvidenceProvider
        from swingpilot.research.prereg_store import PreregistrationStore
        cfg = json.loads(Path(path).read_text(encoding="utf-8"))
        paths = {k: cfg[k] for k in ("registry_path", "prereg_root", "manifest_dir")}
        paths["decisions_dir"] = cfg["decisions_dir"]          # obligatorio: sin valor por defecto del repositorio
        if not all(isinstance(v, str) and Path(v).is_absolute() for v in paths.values()):
            raise ValueError("rutas no absolutas")
        reg = ExperimentRegistry(Path(paths["registry_path"]), Path(paths["decisions_dir"]))
        return EvidenceProvider(registry=reg, prereg_store=PreregistrationStore(Path(paths["prereg_root"])),
                                manifest_dir=Path(paths["manifest_dir"]),
                                selection_inputs={k: Path(v) for k, v in dict(cfg["selection_inputs"]).items()})
    except Exception as exc:                       # noqa: BLE001  Fail-Closed
        _log.warning("--evidence-config inutilizable (%s): ET-10 será UNDETERMINABLE", type(exc).__name__)
        return None


def _real_transport(secrets_file: Path, offset_path: Path | None = None):
    from swingpilot.telegram.transport import TransportConfigError, build_transport_from_file
    try:
        return build_transport_from_file(secrets_file, offset_path=offset_path)
    except TransportConfigError as exc:
        raise CliConfigError(str(exc)) from None


def _real_sources():
    from swingpilot.market_data.public_sources import PublicMarketSources
    return PublicMarketSources()


def _is_int_id(value: str) -> bool:
    """Entero decimal ASCII con signo opcional; rechaza vacío, espacios, decimales y marcadores."""
    return re.fullmatch(r"-?[0-9]+", value) is not None


def main(argv: list[str] | None = None, *, transport_builder: Callable[[Path, Path], object] = _real_transport,
         sources_builder: Callable[[], object] = _real_sources, supervisor: Callable | None = None,
         clock: Callable[[], datetime] | None = None, stop: threading.Event | None = None,
         decision_cycle=None) -> int:
    """Devuelve el código de salida. Los constructores se inyectan en pruebas; los reales no se ejecutan allí."""
    try:
        args = _parser().parse_args(argv)
    except (argparse.ArgumentError, SystemExit) as exc:
        if isinstance(exc, SystemExit) and exc.code in (0, None):      # --help
            return EXIT_OK
        print("argumentos inválidos (python -m swingpilot paper run --help)", file=sys.stderr)
        return EXIT_ARGS
    data_dir, env_file = Path(args.data_dir), Path(args.env_file)
    problems = [n for n, ok in (("--data-dir absoluto y existente", data_dir.is_absolute() and data_dir.is_dir()),
                                ("--env-file absoluto y existente", env_file.is_absolute() and env_file.is_file()),
                                ("--owner-id/--chat-id enteros (el chat puede ser negativo)",
                                 _is_int_id(args.owner_id) and _is_int_id(args.chat_id)),
                                ("--interval finito y > 0", math.isfinite(args.interval) and args.interval > 0),
                                ("--evidence-config absoluto",
                                 args.evidence_config is None or Path(args.evidence_config).is_absolute())) if not ok]
    if problems:
        print("configuración insuficiente: " + "; ".join(problems), file=sys.stderr)
        return EXIT_ARGS
    try:
        transport = transport_builder(env_file, data_dir / "telegram_offset")
    except CliConfigError as exc:
        print(f"configuración insuficiente: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    provider = load_evidence_provider(args.evidence_config)
    from swingpilot.audit import EventStore
    from swingpilot.audit.event_store import RiskAuditStore
    from swingpilot.engines.paper_runner import build_paper_runtime, supervise
    from swingpilot.paper import account
    clk = clock or (lambda: datetime.now(timezone.utc))
    try:
        sources = sources_builder()
    except Exception as exc:                       # noqa: BLE001  solo el nombre del tipo
        print(f"fuentes de mercado no disponibles ({type(exc).__name__})", file=sys.stderr)
        return EXIT_CONFIG

    def factory():
        # PAPER fijo: build_paper_runtime no recibe run_mode. Sin decision_cycle (sin LLM ni fixtures) el proveedor
        # no tiene StrategyEngine al que pasarse (ver informe: pregunta abierta); se pasa solo si hay ciclo.
        audit = RiskAuditStore(data_dir / "audit.db")
        runtime = build_paper_runtime(
            data_dir=data_dir, owner_id=args.owner_id, chat_id=args.chat_id, clock=clk, sources=sources,
            transport=transport, audit_store=audit,
            message_store=EventStore(data_dir / "messages.db"), orchestrator=None,
            decision_cycle=decision_cycle, evidence_provider=provider if decision_cycle is not None else None)
        try:            # AC-044-7: antes de start(), o la reconciliación de arranque quedaría en EXCHANGE_DESYNC
            account.ensure_paper_account(runtime.exchange, sources, audit, clk)
        except BaseException:
            runtime.close()
            raise
        return runtime

    try:
        (supervisor or supervise)(factory, stop or threading.Event(), interval=args.interval)
    except Exception as exc:                       # noqa: BLE001  sin traza (podría arrastrar datos sensibles)
        print(f"proceso Paper terminado por error ({type(exc).__name__})", file=sys.stderr)
        return EXIT_CONFIG
    return EXIT_OK
