# DEC-068 — Estrategia de evidencia y Telegram para G5

**Fecha:** 2026-12-10
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** respuestas del propietario a tres preguntas del Lead.
**Línea base:** `f72ed1e`. **No modifica límites de riesgo ni umbrales.**

## Contexto

DEC-066 exige para entrar en G5 una corrida continua con fuentes públicas reales y Telegram local, y evidencia real (o decisión expresa de imposibilidad) para TC-RM-10, bloqueo del 5 %, stops y recuperación. La nota de cierre de IMPL-5 definía G5 con «transporte reales».

## Decisión

1. **Corrida:** primero solo el plan (`harness/plans/G5_entrada_plan.md`); nada se implementa ni se ejecuta hasta su aprobación.
2. **Evidencia:** TC-RM-10 y el bloqueo mensual del 5 % se mantienen SINTÉTICO: no es un requisito razonable demostrarlos con pérdidas reales. La recuperación se verifica con un reinicio controlado durante una corrida continua. Los stops se intentan con fuentes públicas reales solo mediante una posición de prueba creada por un flujo Paper autorizado; si no se puede sin sortear restricciones, se declara no obtenible antes de v1 y se conserva la evidencia sintética. No se generan pérdidas artificiales ni se modifican límites para satisfacer G5.
3. **Telegram en G5:** local (prevalece DEC-066); el bot real se prueba en G7.

## Alternativas descartadas

- Declarar los cuatro elementos no obtenibles; esperar a que el mercado produzca los eventos; usar el bot real en G5.

## Aplicación

`harness/plans/G5_entrada_plan.md`, `harness/plans/IMPL-5_plan.md`, `implementation/conflict_register.md` (CONF-017), `session-handoff.md`, `progress.md`.
