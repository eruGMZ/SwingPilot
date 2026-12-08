# DEC-047 — Reglas de stops y cierre protector (FEAT-033)

**Fecha:** 2026-12-08
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** respuestas del propietario en sesión (2026-12-08) tras la QA independiente de FEAT-033: todas las recomendaciones.
**Línea base:** `80d02a8`; contrato v1.14; DEC-044. **No modifica el contrato.**

## Contexto

La QA encontró un caso que el contrato no puede cumplir literalmente y tres que no define y que cambian el comportamiento visible o el riesgo.

## Decisión

1. **Reemplazo del stop:** se admite una ventana mínima sin stop. Se coloca el nuevo inmediatamente después de cancelar; si falla, se restaura el anterior o se aplica el cierre protector. CONF-014 registra el conflicto con TC-STOP-012(b); la enmienda va en un lote posterior de CR.
2. **Precio en o bajo el stop, sin stop y con la compra abierta o no verificable:** un intento de cancelar la compra y nueva consulta; si no se confirma terminada, no se vende, se bloquean entradas nuevas y se avisa. Si la compra está terminada, se vende (REQ-G-031(b), por `ENTRY_PENDING → ENTRY_FILLED → EXIT_PENDING`).
3. **Segunda capa («stop alcanzado sin ejecución», data_flow.md §2):** actúa cuando una vela cerrada tocó el stop, ha cerrado además la vela siguiente y la orden de stop sigue abierta sin ejecutarse: se cancela, se vende a mercado, se avisa y se activa MANUAL_REVIEW.
4. **OCO rechazada con el precio sobre el stop:** se coloca un stop individual sin take-profit, se avisa con claridad y se bloquean entradas nuevas hasta la revisión.

## Alternativas descartadas

- Desactivar los ajustes de stop en v1; vender de inmediato lo ejecutado con la compra abierta; esperar cinco minutos o no esperar en la segunda capa; vender la posición ante una OCO rechazada.

## Aplicación

`src/swingpilot/execution/protection.py`, `implementation/conflict_register.md` (CONF-014).
