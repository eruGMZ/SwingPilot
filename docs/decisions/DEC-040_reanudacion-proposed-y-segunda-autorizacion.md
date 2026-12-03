# DEC-040 — PROPOSED al reiniciar y segunda autorización concurrente

**Fecha:** 2026-12-03
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** respuestas del propietario en sesión (2026-12-03) a A1 y D3 de la QA independiente de FEAT-026 («Opus decision manager»); ambas con la opción B.
**Línea base:** `93a19a8`; contrato v1.14; DEC-038, DEC-039. **No modifica el contrato.**

## A1 — Operación en PROPOSED al reiniciar

**Conflicto:** REQ-G-038 ordena `PROPOSED → INVALIDATED` en la recuperación al arrancar (y REQ-G-032 (4) remite a REQ-G-038), pero la tabla de transiciones de REQ-G-037 no lista esa transición.

**Decisión (B):** se interpreta que REQ-G-038 autoriza `PROPOSED → INVALIDATED` **solo en la ruta de recuperación al arrancar**, auditada con motivo REQ-G-038 y sin MANUAL_REVIEW. Por cualquier otra ruta, la transición sigue siendo no listada (REQ-G-037 regla 2). La enmienda de la tabla de REQ-G-037 se incluirá en el siguiente lote de CR (**CONF-013**).

## D3 — Aprobación de una segunda operación con otra ya activa

**Contexto:** el control de la verificación 7 no cuenta `AWAITING_AUTH`, así que pueden esperar dos solicitudes a la vez. REQ-G-037 regla 4 (una sola operación activa; INV-003) no dice cómo tratar el incumplimiento.

**Decisión (B):** si el propietario aprueba una operación mientras otra ocupa un estado de operación activa única, la operación aprobada pasa de `AWAITING_AUTH` a `INVALIDATED` (motivo INV-003, AUTHORIZATION_INVALIDATED), sin bloqueo del sistema. MANUAL_REVIEW se reserva para el incumplimiento de la regla 4 por la ruta genérica de transiciones.

## Aplicación

FEAT-026 (`src/swingpilot/operations/`).
