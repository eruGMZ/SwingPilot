# DEC-072 — Alcance y evaluación de G5

**Fecha:** 2026-12-11
**Propietario:** Erick Uriel Reyes Gómez (puntos 1 y 2)
**Origen:** respuestas del propietario a dos preguntas del Lead tras la evaluación de G5 por Opus; puntos 3 y 4, aplicación del contrato por el Lead.
**Línea base:** `c074e6e`

## Contexto
La primera evaluación de G5 fue FAIL: TC-AC-03/04/15 no tenían resultado ejecutado hasta ORDER_FILLED. El contrato no define «sistema completo» ni exige repetir las pruebas omitidas.

## Decisión
1. G5 cubre la infraestructura de Paper sin el ciclo de decisión cableado en la CLI. La prueba offline cubre el enlace análisis → ejecución.
2. La corrida de 6 h basta frente a las 12 pruebas opt-in omitidas (red real o de pago). Sin uso de red adicional.
3. TC-AC-03 incluye los registros §6 y sigue los padres de data_flow.md §5; se corrigió el código (FEAT-045) en lugar de reducir el criterio.
4. TC-AC-15 se cumple recuperando las versiones por `correlation_id`; el contrato no define el payload de ORDER_FILLED.

## Alternativas descartadas
Cablear un LLM falso en la CLI; exigir LLM real; repetir las 5 pruebas con red; reducir TC-AC-03 mediante CR.

## Aplicación
Prueba `tests/integration/test_tc_ac_03_04_15_order_filled.py`, FEAT-045 y `harness/verification/G5_QA_cierre.md`.

## Aprobación del propietario
El propietario aprobó el registro de G5 como PASS CON OBSERVACIONES directamente en la sesión de operadora en Laptop B, después de que el modo automático de esa sesión bloqueara el primer intento de registro.
