# DEC-038 — Aprobación del plan de IMPL-4 «Integración con riesgo» y autorización de inicio

**Fecha:** 2026-12-03
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** respuestas del propietario en sesión (2026-12-03) a Q48–Q57 de `harness/plans/IMPL-4_plan.md` rev. 2: todas las recomendaciones aprobadas; y «Authorize IMPL-4 start».
**Línea base:** `962e2c1`; contrato v1.14; DEC-004, DEC-010, DEC-017, DEC-037. **No modifica el contrato.**

## Decisiones Q48–Q57

| Q | Decisión |
|---|---|
| Q48 | **A.** IMPL-4 consume el estado de la cuenta por una interfaz `AccountState` (efectivo, BTC, precio, tipo de cambio, comisión, filtros, marca de tiempo, `account_source`); la cuenta virtual de Paper la implementa IMPL-5. Condiciones: (1) en Paper, «saldos reales» (REQ-G-012; RISK_POLICY criterio 1) = la cuenta del libro de Paper; (2) un proveedor de fixtures no puede seleccionarse en ningún modo de ejecución (guarda de modo + prueba); (3) sin proveedor → DATA_UNAVAILABLE, nunca un valor por defecto. |
| Q49 | **A.** Capital inicial de Paper y `MonthlyBaseline`: 3,000 MXN (REQ-G-010, REQ-G-021), convertidos a USDT con el tipo de cambio vigente al iniciar Paper, con la conversión auditada. Independiente de la escala de 10,000 USDT de investigación. |
| Q50 | **A.** Comisión = `max(comisión de la cuenta o ausente, 0.10 %)` por lado (DEC-004 Q3); en Paper la cuenta no informa comisión → 0.10 %; el simulador de IMPL-5 cobra exactamente la comisión usada en el sizing; Live la lee por API. Sin CR (RISK_POLICY: «tasas reales o conservadoras configuradas»). |
| Q51 | **A.** Transporte de Telegram abstracto, probado con transporte falso. Una prueba de humo real con el bot del propietario solo con una línea de DEC específica. El propietario crea el bot y escribe `.env` en persona. |
| Q52 | **B.** RISK_REQUIRES_REVIEW **no se emite en v1**: toda propuesta no aprobable termina en RISK_REJECTED o Fail-Closed; MANUAL_REVIEW se sigue alcanzando por REQ-G-037 regla 3. **CONF-012 sigue OPEN** con esta regla provisional; la CR (esquema §4, transición REQ-G-037, disparadores) se difiere a después de v1. |
| Q53 | **A.** IMPL-4 cubre la operación hasta `AUTHORIZED` y entrega la puerta de ejecución estructural; IMPL-5 la invoca antes de cualquier orden simulada. El criterio de salida de IMPL-4 (architecture.md §7 fila 4) se **demuestra en la frontera de la puerta**; TC-AC-09 (a–d) contra el Execution Engine real es **regresión obligatoria de IMPL-5**. |
| Q54 | **A.** Ninguna corrida LLM real planificada en IMPL-4; fixtures. Una corrida real exige corregir antes O-D3-1/O-D3-2 y una DEC «AUTORIZA: CORRIDA-LLM <run_ref>». |
| Q55 | **A.** Saldo insuficiente: reducir `Q` a lo que el saldo permite (sin apalancamiento, INV-004), redondear hacia abajo por stepSize, recalcular `RiskEffective` y auditar la reducción; si tras reducir no se cumplen minQty/minNotional → RISK_REJECTED (REQ-G-015). Reducir nunca aumenta el riesgo. Nueva prueba TC-PS de saldo insuficiente. |
| Q56 | **A.** El conjunto de bloqueos del Risk Manager rige el control previo a la Fase 3 (REQ-G-096 (3)) solo en Paper y Live; en Research se conserva el comportamiento de IMPL-3. |
| Q57 | **A.** Fallo del envío de la solicitud por Telegram con `AWAITING_AUTH` ya persistido → la operación pasa a `INVALIDATED`, sin bloqueo nuevo; aviso en el siguiente envío correcto. |

## Conciliación de deuda heredada (FEAT-002, FEAT-010)

- **FEAT-002 → DONE.** Ítem diferido: versionado de estrategias (TC-AC-15). Cubierto por FEAT-020 AC-020-1 (estrategias como definiciones versionadas con ID + versión; DONE por DEC-037), con prueba y evidencia en `tests/unit/test_engines.py`.
- **FEAT-010 → DONE.** Ítem diferido: STRATEGY_CANDIDATE real del Strategy Engine. Cubierto por FEAT-020 AC-020-3 y por la corrida real FEAT022-R1 (DEC-036): el Strategy Analyst evaluó un STRATEGY_CANDIDATE real y emitió STRATEGY_ANALYSIS_COMPLETED (`tests/integration/results/FEAT-022_real_2026-12-03T191926Z.json`).

## Decisión

1. **Plan de IMPL-4 aprobado** (`harness/plans/IMPL-4_plan.md` rev. 2 con las respuestas anteriores).
2. **FEAT-023..028 registradas** en `feature_list.json` con criterios de aceptación AC-023-* … AC-028-*.
3. **Inicio de la implementación de IMPL-4 autorizado**, en la secuencia del plan §5 (primero FEAT-023 + FEAT-025). Condiciones: sin corridas LLM reales; sin bot real de Telegram sin línea de DEC; sin endpoints privados de Binance, órdenes, Paper ni Live; sin push; el implementador no hace commit; cada FEAT pasa a DONE solo tras QA independiente.

## Siguiente

FEAT-023 + FEAT-025 («Sonnet implementer»), QA independiente («Opus decision manager»), registro por el Orquestador.
