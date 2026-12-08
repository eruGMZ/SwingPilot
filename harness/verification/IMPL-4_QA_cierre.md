# IMPL-4 — QA independiente de cierre y reevaluación de G4 (IMPL-1..4)

**Fecha:** 2026-12-08. **Revisor:** «Opus decision manager» (sesión sin contexto de las revisiones previas), solo lectura. **Registro:** Lead.

## Dictamen

- Primera pasada sobre `01d1d3a`: **NO CONFORME** (un GAP-CODE).
- Tras la corrección y la re-verificación focalizada: **CONFORME CON OBSERVACIONES**.
- **G4 con alcance IMPL-1..4: PASS CON OBSERVACIONES.** La aprobación del cierre de IMPL-4 es del propietario y está PENDIENTE.

## GAP-CODE-1 (cerrado)

`OperationService.transition()` y `OperationStore.write_transition` permitían `AUTHORIZED → ENTRY_PENDING` sin veredicto, saltando vigencia, bloqueos, integridad, cantidad, precio y consumo único. Latente (sin Execution Engine), pero contrario a la puerta estructural (DEC-038 Q53, AC-028-2). Corrección: solo `consume_verdict` escribe `ENTRY_PENDING`; el intento por el servicio queda registrado y activa MANUAL_REVIEW. Pruebas en `tests/security/test_execution_gate.py`.

## Verificaciones

- Criterio de salida: veredicto alterado, reutilizado o falsificado, hash del registro, identidad, vencimiento, bloqueos en la puerta, reinicio e INV-003: sin rutas alternativas.
- Residuos finales de FEAT-028 (incluida la causalidad de los eventos de operación hacia TRADE_PROPOSAL): conformes.
- Alcance FEAT-023..028: cada AC con implementación y pruebas.
- Clasificación: matriz TC-RM conforme; pruebas de FEAT-028 SINTÉTICO.

## Observaciones (no bloquean)

1. `verify_verdict`/`consume_verdict` no re-verifican vigencia ni bloqueos al consumir (obligación de FEAT-026; **bloqueante en IMPL-5**).
2. `on_equity_update` solo se llama en el primer ciclo del mes: MONTHLY_DRAWDOWN_LOCK no se reevalúa durante el mes (la verificación 8 del Risk Manager sí rechaza en cada evaluación). Obligación IMPL-5.
3. `analysis_from_store` enlaza por `correlation_id` y último RISK_APPROVED, no por `authorization_id`.

## Deuda DONE-PARTIAL (recomendación; sin cambio de status hasta la aprobación)

- FEAT-011 y FEAT-012 → DONE (heredan la re-ejecución SINTÉTICO de FEAT-028).
- FEAT-006 → DONE con salvedad: límite en la consola de Anthropic (acción manual) y llamadas fallidas facturables (G6).
- FEAT-007 sigue DONE-PARTIAL: Fiscal Ledger (IMPL-5), permisos e IP de la clave de Binance (IMPL-6), G6.

## Evidencia

`.venv/bin/pytest -q tests/unit tests/security tests/integration` → **2323 passed, 5 skipped** (2026-12-08, con la corrección).

**No cubierto por presupuesto del revisor:** relectura de DEC-038..041 y CONF-012/013; inspección línea a línea de `test_feat028_cycle.py`, `risk/manager.py` y los comandos de riesgo de `telegram/bot.py`. G4 no incluye suite completa re-ejecutada por el revisor.
