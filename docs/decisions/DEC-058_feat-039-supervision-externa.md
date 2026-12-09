# DEC-058 — FEAT-039 Supervisión externa compatible con Laptop B

**Fecha:** 2026-12-09
**Propietario:** Erick Uriel Reyes Gómez (plan aprobado en DEC-055; alcance D2 en DEC-054); decisiones técnicas del Lead.
**Origen:** FEAT-039 de `harness/plans/WP-9a_plan.md`; QA independiente («Opus decision manager», solo lectura): CONFORME sin GAP-CODE; GAP-DOC-1 y dos puntos de decisión resueltos en una ronda de corrección.
**Línea base:** `7d7f32b`; DEC-044 Q64=B, DEC-054, DEC-055, DEC-056, DEC-057. **No modifica el contrato.**

## Decisión (parámetros técnicos)

1. **Entrega:** unidad de usuario `swingpilot-paper.service` (`Restart=on-failure`, `RestartPreventExitStatus=2 3`, `RestartSec=30`, límite 5 en 600 s, sin `ExecStartPre`, sin token: solo la ruta de `--env-file`), `swingpilot-heartbeat-watch.service` y `.timer` (con `OnUnitInactiveSec=60s`), `scripts/heartbeat_watch.py` (solo librería estándar) y `docs/operacion/supervision-externa.md`. Sin dependencias del entorno gráfico.
2. **Vigilante:** la antigüedad se calcula con la marca de tiempo del latido (no con mtime); ausente, ilegible, grande, mal formado, no finito, futuro, STOPPED o más antiguo que el umbral cuenta como obsoleto (Fail-Closed). Umbral configurable, por defecto 120 s; rechaza valores ≤ intervalo + sondeo + HTTP (30 + 10 + 20 = 60 s). El latido se escribe al final de cada ciclo, por lo que demuestra avance del bucle.
3. **Un solo proceso:** un único `ExecStart` tipo simple y el cerrojo del proceso; los códigos de salida 2 y 3 no se reinician (el 3 agrupa cerrojo retenido, reinicios agotados y configuración). Ningún reinicio automatiza `confirm_startup`: el arranque pasa por la reconciliación existente.
4. **D1 (decisión del Lead):** la CLI rechaza `--owner-id` y `--chat-id` que no sean enteros (el chat puede ser negativo), de modo que una unidad con los marcadores `CAMBIAR_*` falla al arrancar en lugar de ejecutarse sin avisos al propietario.
5. **D2 (decisión del Lead):** el vigilante comprueba solo vivacidad (DEGRADED y SAFE_MODE cuentan como vivos; Telegram informa del estado). Cualquier parada, incluso un SIGTERM limpio, alerta tras el umbral salvo que se detenga también el temporizador. Candidato antes de G7: «DEGRADED durante N chequeos → alerta».
6. **La unidad se edita en la copia** (sin drop-in; los marcadores están dentro de `ExecStart`).
7. **Alternativas descartadas:** drop-in con reinicio de `ExecStart=`; `ExecStartPre` para validar los identificadores; vigilar el estado en lugar de la vivacidad en WP-9a.

## Alcance verificado y diferido

Probado en Laptop A con procesos y latidos simulados; no se ejecutó `systemctl` ni `systemd-analyze` ni se tocó Laptop B. **Antes de G7 (DEC-044 Q64=B):** desplegar y validar en Laptop B (Linux Mint XFCE), incluyendo la versión mínima de systemd (≥ 245, sin verificar) y que el temporizador siga disparando tras un servicio fallido.

## Aplicación

`deploy/systemd/user/*`, `scripts/heartbeat_watch.py`, `docs/operacion/supervision-externa.md`, `engines/paper_cli.py`; `tests/unit/test_supervision.py`, `tests/unit/test_paper_cli.py`; `feature_list.json` v1.49.0.
