# DEC-045 — Aprobación del plan de IMPL-5 y autorización de inicio

**Fecha:** 2026-12-08
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** respuesta del propietario en sesión (2026-12-08): «Approve and start».
**Línea base:** `3cd12df`; contrato v1.14; DEC-043, DEC-044. **No modifica el contrato.**

## Contexto

El plan `harness/plans/IMPL-5_plan.md` rev. 3 propone FEAT-029..036 con Q58–Q66 resueltas. Las correcciones de la rev. 2 no tuvieron una segunda revisión independiente; cada FEAT tendrá su QA.

## Decisión

1. **Plan de IMPL-5 aprobado.** FEAT-029..036 se registran con status PENDING y sus criterios de aceptación.
2. **Inicio de la implementación autorizado**, con órdenes exclusivamente simuladas, QA independiente por FEAT y un commit por FEAT.
3. **Parámetros técnicos** (Lead, conservadores, sujetos a QA): comisión simulada cobrada en USDT, como supone el sizing; la vela de 1 min que contiene la colocación de un stop o take-profit sí se evalúa, y en ella el relleno es al precio del nivel y no a la apertura.

## Alternativas descartadas

- Aprobar sin iniciar; revisar el plan antes de registrar las FEAT.

## Aplicación

`feature_list.json` v1.36.0, plan, `session-handoff.md`, `progress.md`. No autoriza corridas LLM reales, bot real de Telegram, Binance privado, órdenes reales, Live, dependencias nuevas ni push.
