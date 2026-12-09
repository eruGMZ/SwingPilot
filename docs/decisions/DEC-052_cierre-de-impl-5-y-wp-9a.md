# DEC-052 — Cierre de IMPL-5 y paquete WP-9a «Paper operable»

**Fecha:** 2026-12-09
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** QA independiente de cierre de IMPL-5 (`harness/verification/IMPL-5_QA_cierre.md`) y respuesta del propietario en sesión (2026-12-09): recomendación aceptada.
**Línea base:** `d128b3d`; contrato v1.14; DEC-045..051. **No modifica el contrato.**

## Contexto

IMPL-5 (FEAT-029..036) está DONE y G4 IMPL-1..5 queda PASS CON OBSERVACIONES. La QA halló un GAP-DOC: lo necesario para operar Paper (CLI real, transporte real de Telegram con intake, supervisión externa/Laptop B, configuración del EvidenceProvider, medición de USDTMXN, corrida con fuentes públicas reales) estaba rotulado «IMPL-6», que es Live y queda fuera de v1. Sin intake real de Telegram Paper no sale del modo seguro.

## Decisión

1. **IMPL-5 se cierra** con G4 IMPL-1..5 PASS CON OBSERVACIONES.
2. **Se crea el paquete WP-9a «Paper operable», previo a G5** con: CLI y punto de entrada real; transporte real de Telegram con intake (requiere su propia línea de autorización bajo DEC-038 Q51/Q54 y DEC-044 Q64=B antes de usar un bot real); supervisión externa y Laptop B (Q64=B); origen de configuración del EvidenceProvider; medición de frecuencia de USDTMXN (obligación de FEAT-030; requiere autorización de red); corrida de humo con fuentes públicas reales; re-ejecución de las pruebas SINTÉTICO que dependan de esas fuentes. IMPL-6 conserva solo lo de Binance privado y Live.
3. **Endurecimiento previo al cierre (OBS-1/2/3):** sin reconciliación previa al ciclo exitosa no se decide ni se entra; `confirm_startup` no libera las entradas si el arranque terminó con fallos; sin `authorization_id` en la aprobación el análisis falla cerrado.
4. **Housekeeping:** etiqueta «COMPLETO (frontera Paper)» en la matriz TC-RM; FEAT-007 sigue DONE-PARTIAL (su parte de Fiscal Ledger la cierra FEAT-031); REQ-G-P08 (consulta al contador) se asigna a G6/propietario; CONF-012/013/014 siguen OPEN.

## Alternativas descartadas

G7 liberando solo infraestructura (contradice Q64=B); reabrir FEAT-036.

## Aplicación

`feature_list.json` v1.45.0 (obligaciones «IMPL-6» de Paper operable → WP-9a), `harness/verification/IMPL-5_QA_cierre.md`, `harness/plans/IMPL-5_plan.md`.
