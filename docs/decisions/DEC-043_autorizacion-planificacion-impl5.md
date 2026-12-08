# DEC-043 — Autorización de la planificación de IMPL-5 «Paper Trading»

**Fecha:** 2026-12-08
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** respuesta del propietario en sesión (2026-12-08) a la pregunta de autorización de la planificación de IMPL-5: «Plan only».
**Línea base:** `cb18b43`; contrato v1.14; DEC-017 (Q41), DEC-028, DEC-038, DEC-042. **No modifica el contrato.**

## Contexto

IMPL-4 está CERRADA (DEC-042). WP-8 / IMPL-5 (Paper Execution Engine) es el siguiente paquete del SOW y no tenía autorización vigente.

## Decisión

1. **Se autoriza únicamente la planificación de IMPL-5 / WP-8:** `harness/plans/IMPL-5_plan.md` con FEAT propuestas, criterios de aceptación, obligaciones heredadas, preguntas abiertas y revisión independiente de solo lectura.
2. Las FEAT propuestas no se registran en `feature_list.json` hasta que el propietario apruebe el plan.
3. El inicio de la implementación exige una autorización posterior y explícita.

## Alternativas descartadas

- Planificar y actualizar a la vez las secciones de estado del SOW: no se eligió.
- No planificar todavía: bloquea WP-8 y WP-9.

## Aplicación

No autoriza código de IMPL-5, Paper, Telegram real, corridas LLM, Binance privado, órdenes, Live ni push.
