#!/usr/bin/env python3
"""CLI de medición de frecuencia de USDTMXN (FEAT-040). Solo lectura; sin red salvo --allow-network.

Uso (corrida real, solo tras autorización/QA):
  .venv/bin/python scripts/fx_frequency.py --allow-network --out-dir <dir> \
      --samples 120 --duration-s 1800 --poll-s 15 --max-requests 800
Sin --allow-network se rechaza (código 2) antes de construir ningún transporte.
Códigos: 0 corrida completa con muestras válidas en ambas rutas; 1 detenida antes de tiempo (429/418/403,
tope, Ctrl-C) o alguna ruta sin muestras válidas (informe escrito igualmente); 2 uso/configuración.
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from swingpilot.market_data import fx_frequency as F  # noqa: E402
from swingpilot.market_data.binance_public import BinancePublicClient, _urllib_transport  # noqa: E402
from swingpilot.market_data.public_sources import PublicMarketSources  # noqa: E402


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--allow-network", action="store_true", help="autoriza GET públicos de solo lectura")
    p.add_argument("--out-dir", required=True, type=Path)
    p.add_argument("--samples", type=int, default=F.DEFAULT_SAMPLES)
    p.add_argument("--duration-s", type=float, default=F.DEFAULT_DURATION_S)
    p.add_argument("--poll-s", type=float, default=F.DEFAULT_POLL_S)
    p.add_argument("--max-requests", type=int, default=F.DEFAULT_MAX_REQUESTS)
    return p


def main(argv=None, *, inner_transport=None, clock=None, sleep=None) -> int:
    """`inner_transport`/`clock`/`sleep` solo los inyectan las pruebas."""
    args = _parser().parse_args(argv)
    if not args.allow_network:
        print("RECHAZADO: sin --allow-network no se realiza ninguna petición.", file=sys.stderr)
        return 2
    try:
        F.validate_config(args.samples, args.duration_s, args.poll_s)
        inner = inner_transport or (lambda url: _urllib_transport(url, timeout=F.HTTP_TIMEOUT_S))
        guard = F.GuardedTransport(inner, args.max_requests)
        args.out_dir.mkdir(parents=False, exist_ok=True)  # antes de medir: un fallo aquí no pierde datos
        if not args.out_dir.is_dir():
            raise ValueError("--out-dir no es un directorio")
    except (ValueError, OSError) as exc:
        print(f"configuración inválida: {exc}", file=sys.stderr)
        return 2
    import time
    clock = clock or (lambda: datetime.now(timezone.utc))
    sleep = sleep or time.sleep
    sources = PublicMarketSources(BinancePublicClient(transport=guard), clock=clock, sleep=sleep)
    try:
        report = F.measure(sources, guard=guard, clock=clock, sleep=sleep, samples=args.samples,
                           duration_s=args.duration_s, poll_s=args.poll_s)
    except Exception as exc:
        report = getattr(exc, "partial_report", None)
        if report is None:
            print(f"error: {type(exc).__name__}", file=sys.stderr)
            return 1
        try:
            print(f"error: {type(exc).__name__}; informe parcial: {F.write_report(report, args.out_dir)}",
                  file=sys.stderr)
        except Exception as werr:
            print(f"error al escribir el informe parcial: {type(werr).__name__}", file=sys.stderr)
        return 1
    try:
        path = F.write_report(report, args.out_dir)
    except Exception as exc:
        print(f"error al escribir el informe: {type(exc).__name__}", file=sys.stderr)
        return 1
    counts = {k: (v["summary"]["ok"], v["summary"]["failed"]) for k, v in report["paths"].items()}
    print(f"informe: {path} (ok,fallos por ruta={counts}; parada={report['run']['stop_reason']})")
    early = report["run"]["stop_reason"] != "samples_reached" and report["run"]["stop_reason"] != "duration_reached"
    no_data = any(v["summary"]["ok"] == 0 for v in report["paths"].values())
    return 1 if early or no_data else 0


if __name__ == "__main__":
    sys.exit(main())
