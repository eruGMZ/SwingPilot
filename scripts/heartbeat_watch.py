#!/usr/bin/env python3
"""Vigilante del latido de SwingPilot Paper (FEAT-039). Solo biblioteca estándar.

Lee `heartbeat.json` ({"timestamp_utc": "%Y-%m-%dT%H:%M:%SZ", "state": str, "iteration": int}) y sale:
  0 = vivo (latido válido y reciente, estado distinto de STOPPED)
  1 = VENCIDO (ausente, ilegible, mal formado, no finito, futuro, STOPPED o más viejo que --stale-after)
  2 = uso/configuración inválida del propio vigilante
Fail-Closed: cualquier duda cuenta como vencido. Nunca imprime el contenido del archivo ni secretos
(solo ruta, edad, estado e iteración ya validados).
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

EXIT_OK, EXIT_STALE, EXIT_USAGE = 0, 1, 2
POLL_S, HTTP_S, FUTURE_SKEW_S = 10.0, 20.0, 5.0     # sondeo Telegram, HTTP (transport.py), tolerancia de reloj
DEFAULT_INTERVAL, DEFAULT_STALE_AFTER = 30.0, 120.0
_MAX_BYTES = 4096


def evaluate(path: Path, now: float, stale_after: float) -> tuple[bool, str]:
    """(vivo, motivo). El motivo no contiene datos del archivo salvo valores ya validados."""
    try:
        with open(path, "rb") as fh:
            raw = fh.read(_MAX_BYTES + 1)
    except OSError:
        return False, "latido ausente o ilegible"
    if len(raw) > _MAX_BYTES:
        return False, "latido mal formado (tamaño)"
    try:
        body = json.loads(raw.decode("utf-8"), parse_constant=_reject)
        ts, state, it = body["timestamp_utc"], body["state"], body["iteration"]
        if not (isinstance(ts, str) and isinstance(state, str) and type(it) is int and it >= 0):
            raise ValueError
        beat = datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    except (ValueError, KeyError, TypeError, UnicodeDecodeError, OverflowError):
        return False, "latido mal formado"
    age = now - beat
    if not math.isfinite(age):
        return False, "latido no finito"
    if age < -FUTURE_SKEW_S:
        return False, "latido con fecha futura"
    if state == "STOPPED":
        return False, f"proceso detenido (STOPPED, iteración {it})"
    if age > stale_after:
        return False, f"latido VENCIDO: edad {age:.0f} s > {stale_after:.0f} s (estado {state[:32]!r}, iteración {it})"
    return True, f"latido vivo: edad {max(age, 0):.0f} s (estado {state[:32]!r}, iteración {it})"


def _reject(_name: str):
    raise ValueError("constante no finita")


def _finite_pos(text: str) -> float:
    value = float(text)
    if not (math.isfinite(value) and value > 0):
        raise argparse.ArgumentTypeError("debe ser finito y > 0")
    return value


def main(argv: list[str] | None = None, *, now: float | None = None) -> int:
    p = argparse.ArgumentParser(description="Vigilante del latido de SwingPilot Paper")
    p.add_argument("--heartbeat", required=True, type=Path)
    p.add_argument("--interval", type=_finite_pos, default=DEFAULT_INTERVAL, help="--interval del proceso (s)")
    p.add_argument("--stale-after", type=_finite_pos, default=DEFAULT_STALE_AFTER)
    try:
        args = p.parse_args(argv)
    except SystemExit as exc:
        return EXIT_OK if exc.code in (0, None) else EXIT_USAGE
    floor = args.interval + POLL_S + HTTP_S
    if not args.stale_after > floor:
        print(f"configuración inválida: --stale-after debe ser > {floor:.0f} s (interval + sondeo + HTTP)",
              file=sys.stderr)
        return EXIT_USAGE
    alive, reason = evaluate(args.heartbeat, time.time() if now is None else now, args.stale_after)
    print(f"{'OK' if alive else 'ALERTA'}: {reason} [{args.heartbeat}]", file=sys.stdout if alive else sys.stderr)
    return EXIT_OK if alive else EXIT_STALE


if __name__ == "__main__":
    sys.exit(main())
