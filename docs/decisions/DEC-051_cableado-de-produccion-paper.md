# DEC-051 — Cableado de producción de Paper (FEAT-036)

**Fecha:** 2026-12-09
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** respuestas del propietario en sesión (2026-12-09), todas las recomendaciones, tras la QA independiente de FEAT-036 («Opus decision manager»); decisiones técnicas del Lead.
**Línea base:** `3518f6a`; contrato v1.14; DEC-045, DEC-048..050. **No modifica el contrato.**

## Decisión

**Del propietario**
1. **AC-036-3:** las pruebas nuevas con cuenta y motor reales cuentan como la re-ejecución de cada criterio TC-RM (los originales sintéticos no pueden ejecutarse literalmente); mapeo 1 a 1 en `IMPL-4_TC-RM_matrix.md`. Los 33 casos de FEAT-028 con cuenta PAPER_LEDGER se re-ejecutan sin cambiar aserciones.
2. **EvidenceProvider:** se pasa por parámetro (`build_paper_runtime(evidence_provider=...)`); el origen de la configuración (rutas) se difiere a IMPL-6 con la CLI real. Sin proveedor, ET-10 es UNDETERMINABLE y Paper falla cerrado (NO_APPROVED_STRATEGY).
3. **`regime_state`:** solo en memoria; un reinicio lo restablece y exige reconfirmar el régimen antes de proponer (falla cerrado; con prueba).

**Técnicas del Lead**
4. Punto de entrada programático (`build_paper_runtime` + `supervise`); la CLI real y el transporte real de Telegram se difieren a IMPL-6 (DEC-045). El reinicio automático es en proceso; la supervisión externa es de IMPL-6.
5. El runner dispara `execute_entry` para operaciones AUTHORIZED (la puerta revalida; `GateRejected` se avisa una vez por operación). Paper se compone solo en `paper_runner`.
6. Risk Analyst ligado por `authorization_id`: `analysis_lookup(correlation_id, authorization_id)`; el ÚLTIMO `RISK_APPROVED` debe coincidir, si no, falla cerrado. Por defecto `analysis_from_store`; un lookup que no acepte `authorization_id` se rechaza.
7. «Stop igual» no se aplica en `adjust_stop` (B.6: `requested_stop > current_stop`).
8. Intake de actualizaciones de Telegram inyectable (transporte falso); el transporte HTTP real queda sin intake hasta IMPL-6.
9. Hallazgo: la verificación 7 solo cuenta AUTHORIZED…EXIT_PENDING; la 13 cubre RISK_APPROVED y AWAITING_AUTH (DEC-040 D3). Una propuesta distinta puede obtener un segundo RISK_APPROVED mientras la primera espera autorización.

## Alternativas descartadas

Originales con modo dual; definir ya el origen de la configuración del EvidenceProvider; persistir `regime_state` en `state.db`.

## Aplicación

`src/swingpilot/engines/{paper_runner,production,strategy}.py`, `src/swingpilot/execution/lock.py`, `src/swingpilot/telegram/bot.py`, `harness/verification/IMPL-4_TC-RM_matrix.md`.
