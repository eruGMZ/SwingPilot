# DEC-057 — FEAT-038 Intake de Telegram por long polling

**Fecha:** 2026-12-09
**Propietario:** Erick Uriel Reyes Gómez (plan aprobado en DEC-055); decisiones técnicas del Lead.
**Origen:** FEAT-038 de `harness/plans/WP-9a_plan.md`; QA independiente («Opus decision manager», solo lectura): NO DONE con 1 GAP-CODE (GAP-1); re-verificación focalizada tras una ronda de corrección: CONFORME.
**Línea base:** `0e0a5fe`; DEC-038 Q51, DEC-044, DEC-051, DEC-055, DEC-056. **No modifica el contrato.**

## Decisión (parámetros técnicos)

1. **Intake:** `HttpTelegramTransport.get_updates` por `getUpdates` (long polling, `allowed_updates` = message y callback_query; sin puerto entrante). Sondeo 10 s, HTTP 20 s. El offset (update_id+1) se confirma solo tras procesar (iterador perezoso) y se persiste de forma atómica (`telegram_offset` en `data-dir`, `O_NOFOLLOW`, 0600, fsync del archivo y del directorio). La CLI siempre lo pasa. Cualquier error de transporte, JSON o `ok:false` → sin actualizaciones y sin avanzar el offset.
2. **GAP-1 (validez del comando):** `/confirm_startup`, `/release_manual_review`, `/release_drawdown`, `/confirm_desync` y `/loss_step` solo se aceptan con `message.date` entero (no bool), no anterior al arranque del bot, con antigüedad ≤ AUTH_VALIDITY (30 min) y no más de 60 s en el futuro. Rechazo: sin cambio de estado, evento de auditoría `STALE_OWNER_COMMAND` y aviso «reenvíalo» una vez por comando. `/revoke` y los botones no cambian (reducen riesgo y ya están acotados por estado).
3. **Poison pill (opción C, decisión técnica del Lead):** tras 3 fallos del mismo `update_id` (contador en memoria) se confirma sin acción, se registra `UPDATE_DISCARDED`, se avisa al propietario una vez y el lote continúa. Un `update_id` inválido sigue fallando cerrado. **Límite aceptado:** en los fallos 1 y 2 el resto del lote espera al siguiente sondeo (`/revoke` y `/exit` se retrasan como máximo 2 sondeos).
4. Aviso al propietario una vez por causa para fallos repetidos y para fallo de persistencia del offset.
5. **Alternativas descartadas:** seguir bloqueando (A); descartar al primer fallo (B); mover el filtro de antigüedad al transporte.

## Obligaciones diferidas (OBS no bloqueantes)

- OBS-1: si falla la escritura de `UPDATE_DISCARDED`, la actualización se confirma igualmente (solo log y aviso); decidir si debe seguir bloqueada sin registro.
- OBS-2: offset ilegible o corrupto → intake caído en silencio (solo un warning); avisar al propietario una vez.
- OBS-3: `STALE_OWNER_COMMAND` y `UPDATE_DISCARDED` reutilizan `HUMAN_AUTHORIZATION`; evaluar un tipo propio.
- FEAT-039: el umbral de latido obsoleto del vigilante debe superar intervalo + sondeo (10 s) + HTTP (20 s) + trabajo.

## Aplicación

`telegram/transport.py`, `telegram/bot.py`, `operations/service.py`, `engines/paper_runner.py`, `engines/paper_cli.py`; `tests/unit/test_telegram_intake.py`, `test_telegram_bot.py`, `test_paper_cli.py`, `tests/integration/test_feat036_*.py` (los ayudantes añaden `date`; sin aserciones debilitadas); `feature_list.json` v1.48.0.
