# DEC-039 — Liberación de DATA_UNAVAILABLE y EXCHANGE_DESYNC

**Fecha:** 2026-12-03
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** respuesta del propietario en sesión (2026-12-03), opción B, a la pregunta Q3 de la QA independiente de FEAT-024 («Opus decision manager»).
**Línea base:** `8ac6980`; contrato v1.14; DEC-038. **No modifica el contrato.**

## Contexto

REQ-G-024 dispone que «los demás bloqueos siguen sus propias reglas de liberación», pero el contrato no escribe ninguna regla de liberación para DATA_UNAVAILABLE ni para EXCHANGE_DESYNC. Es una precisión de implementación dentro del contrato, no una CR.

## Decisión

1. **DATA_UNAVAILABLE** se libera automáticamente cuando el sistema vuelve a verificar los datos.
2. **EXCHANGE_DESYNC** se libera solo cuando concurren **una reconciliación correcta** y **la confirmación del propietario**, en cualquier orden.
3. Toda liberación de estas condiciones registra **evidencia estructurada** en el evento LOCK_RELEASED: qué se re-verificó, cuándo y con qué fuente. No basta un motivo en texto libre.

## Alternativas descartadas

- A) Liberación automática de ambas: una discrepancia con el exchange podría resolverse sin que el propietario la vea.
- C) Ambas con confirmación del propietario: una caída breve de datos bloquearía la operación hasta su intervención, sin ganancia de seguridad.

## Aplicación

FEAT-024 (`src/swingpilot/risk/states.py`).
