#!/usr/bin/env python3
"""CLI de la corrida de humo de Paper con fuentes públicas (FEAT-041). Solo lectura.

Uso (corrida real, solo tras autorización/QA):
  .venv/bin/python scripts/paper_smoke.py --allow-network --out-dir <dir>
Sin --allow-network se rechaza (código 2) antes de construir ningún transporte.
Códigos: 0 todas las comprobaciones pasaron; 1 alguna falló (informe escrito) o no se pudo escribir;
2 uso/configuración.
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from swingpilot.market_data import paper_smoke as S  # noqa: E402
from swingpilot.market_data.binance_public import BinancePublicClient, _urllib_transport  # noqa: E402
from swingpilot.market_data.public_sources import PublicMarketSources  # noqa: E402


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--allow-network", action="store_true", help="autoriza GET públicos de solo lectura")
    p.add_argument("--out-dir", required=True, type=Path)
    p.add_argument("--max-requests", type=int, default=S.DEFAULT_MAX_REQUESTS)
    return p


def main(argv=None, *, inner_transport=None, clock=None, sleep=None) -> int:
    """`inner_transport`/`clock`/`sleep` solo los inyectan las pruebas."""
    args = _parser().parse_args(argv)
    if not args.allow_network:
        print("RECHAZADO: sin --allow-network no se realiza ninguna petición.", file=sys.stderr)
        return 2
    try:
        if not 1 <= args.max_requests <= S.HARD_MAX_REQUESTS:
            raise ValueError(f"max_requests fuera de rango 1..{S.HARD_MAX_REQUESTS}")
        inner = inner_transport or (lambda url: _urllib_transport(url, timeout=S.HTTP_TIMEOUT_S))
        guard = S.GuardedTransport(inner, args.max_requests, endpoints=S.ENDPOINTS)
        args.out_dir.mkdir(parents=False, exist_ok=True)
    except (ValueError, OSError) as exc:
        print(f"configuración inválida: {exc}", file=sys.stderr)
        return 2
    import time
    clock = clock or (lambda: datetime.now(timezone.utc))
    sources = PublicMarketSources(BinancePublicClient(transport=guard), clock=clock, sleep=sleep or time.sleep)
    try:
        report = S.run_smoke(sources, guard=guard, clock=clock, out_dir=args.out_dir)
        path = S.write_report(report, args.out_dir)
    except Exception as exc:
        print(f"error: {type(exc).__name__}", file=sys.stderr)
        return 1
    failed = [c["name"] for c in report["checks"] if not c["passed"]]
    print(f"informe: {path} (resultado={report['result']}; GET={report['requests']['made']}; fallos={failed})")
    return 0 if report["result"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
