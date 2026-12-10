# DEC-070 — Propuesta de prueba de FEAT-044 (AC-044-5)

**Fecha:** 2026-12-10
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** respuestas del propietario a tres preguntas del Lead, tras el dictamen de solo lectura de Opus (sesión de producción).
**Línea base:** `9d7630b`

## Contexto
`paper run` compone `orchestrator=None`; sin evaluación bien formada del Risk Analyst (DEC-041) la propuesta inyectada queda INVALIDATED. El contrato no define los valores de una propuesta de prueba y DEC-044 Q58 solo admite estrategias APPROVED en Paper (no existe ninguna).

## Decisión
1. Solo en el lanzador, un cliente LLM falso para el Risk Analyst dentro del `AIOrchestrator` real: `model` = `stub-sintetico`, sin presupuesto ni ledger, rotulado SINTÉTICO. Es una segunda sustitución sintética, además de la aprobada en DEC-069.
2. Excepción única a DEC-044 Q58, solo para la corrida de FEAT-044: `strategy_id` = `SINTETICO-G5-P3`, `strategy_version` = `0.0.0-sintetico`. Q58 sigue vigente.
3. Entrada: precio real al inyectar ±0,5 %. Stop 2 % bajo la entrada, objetivo 4 % sobre ella, fijados de antemano y sin ajustar. Límites sin cambios.
4. Una sola inyección por directorio de datos; un rechazo o INVALIDATED es un resultado válido, sin reintento.

## Alternativas descartadas
Sin posición de prueba; `analysis_lookup` fijo; sembrar un mensaje RISK_ANALYSIS (falsifica un mensaje de agente); usar la estrategia de fixture; stop 1 % / objetivo 2 %; stop por ATR.

## Aplicación
AC-044-5 de FEAT-044. La evaluación y la propuesta nunca se presentan como reales. No demuestra nada sobre un LLM real. Registrado en CONF-018.
