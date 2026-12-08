# DEC-042 — Cierre de IMPL-4 y conciliación de deuda

**Fecha:** 2026-12-08
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** respuestas del propietario en sesión (2026-12-08): «Approve closure» y «006, 011, 012 done».
**Línea base:** `02c2949`; contrato v1.14; DEC-038..041. **No modifica el contrato.**

## Contexto

FEAT-023..028 están DONE. La QA independiente de cierre (`harness/verification/IMPL-4_QA_cierre.md`) dictaminó CONFORME CON OBSERVACIONES y G4 con alcance IMPL-1..4 PASS CON OBSERVACIONES, tras cerrar GAP-CODE-1 (2323 passed, 5 skipped).

## Decisión

1. **IMPL-4 queda CERRADA.** G4 es PASS con observaciones para IMPL-1..4.
2. **FEAT-006, FEAT-011 y FEAT-012 pasan a DONE.** En FEAT-006 quedan pendientes el límite de gasto en la consola de Anthropic (acción manual del propietario) y las llamadas fallidas facturables (G6).
3. **FEAT-007 sigue DONE-PARTIAL:** Fiscal Ledger (IMPL-5), permisos e IP de la clave de Binance (IMPL-6) y G6.
4. Las observaciones pasan a IMPL-5: re-verificar vigencia y bloqueos al consumir el veredicto (**bloqueante en IMPL-5**), `on_equity_update` en cada cambio de equity, enlace de la evaluación del Risk Analyst por `authorization_id` y re-ejecución de las pruebas SINTÉTICO.

## Alternativas descartadas

- Corregir las observaciones antes de cerrar: parte requiere el Execution Engine, que no existe todavía.
- Mantener FEAT-006 en DONE-PARTIAL hasta fijar el límite en la consola: no queda implementación pendiente.

## Aplicación

`feature_list.json` (`impl4_exit_summary`), `harness/gates/gate_status.json`. No autoriza IMPL-5, Telegram real, corridas LLM, Binance privado, órdenes, Paper, Live ni push.
