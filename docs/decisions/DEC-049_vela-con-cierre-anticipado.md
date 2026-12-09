# DEC-049 — Vela de 1 minuto con cierre anticipado (obligación de FEAT-030)

**Fecha:** 2026-12-09
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** respuesta del propietario en sesión (2026-12-09), recomendación aceptada.
**Línea base:** `e884072`; contrato v1.14; DEC-045. **No modifica el contrato.**

## Contexto

FEAT-030 dejó pendiente qué hacer si una vela de 1 minuto con cierre anticipado (`EarlyCloseCandle`) impide reproducir precios. Bloqueaba FEAT-035.

## Decisión

Fail-closed: la vela se trata como no disponible (`DataUnavailable`); aviso visible, reintento hasta que exista una vela cerrada válida, y nunca un precio estimado ni reconstruido. La operación puede permanecer en EXIT_PENDING; las acciones de protección no se bloquean (INV-012).

## Alternativas descartadas

- Reconstruir desde la última vela válida (introduce precio estimado en el ledger fiscal).
- Anulación manual por Telegram (convertiría a Telegram en fuente de datos; el contrato lo prohíbe).

## Aplicación

FEAT-035 y FEAT-036; `harness/plans/IMPL-5_plan.md`.
