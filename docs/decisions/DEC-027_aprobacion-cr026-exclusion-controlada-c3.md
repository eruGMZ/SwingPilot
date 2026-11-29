# DEC-027 — Aprobación de CR-026: exclusión controlada C3_EARLY_CLOSE en la snapshot de desarrollo D4

**Fecha:** 2026-11-28
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** instrucción del propietario «Execute CR026-CONTRACT only» (2026-11-28) con autorización explícita; Resoluciones A–H y P1–P8 (P1=C, P2=D, P3=B, P4=B, P5=B, P6=C, P7=B, P8=B).
**Línea base:** `f77a382`; contrato v1.13 → **v1.14**; esquema contractual de manifiesto 2.0.0 → **2.1.0**. Detalle: `harness/change_requests/CR-026_exclusion-controlada-c3-snapshot-desarrollo.md`.

## Decisión

| N.º | Elemento | Decisión |
|---|---|---|
| A | Línea base | `f77a382` es la línea base consolidada oficial. |
| B | Naturaleza | CR026-CONTRACT es una intervención solo documental y contractual. |
| C | Registro | CR-026 y DEC-027 registradas; contrato v1.14; manifiesto 2.1.0 (**solo contractual**: sin soporte en ejecución). |
| D | Coincidencia | Las 36 anomalías C3 deben coincidir exactamente con la lista permitida (`0f251a40…c3dd`); toda discrepancia aborta la construcción (fallo cerrado). |
| E | Fronteras | OOS, LOCKBOX, contexto, PAPER y LIVE siguen estrictos; sin exclusiones controladas. |
| F | Features | FEAT-015 reabierta (IN_PROGRESS); FEAT-016 conserva DONE. |
| G | Recursos | 10K tokens objetivo, Sonnet Medium, cero subagentes. |
| H | Bloqueos | Implementación funcional, descargas reales, D4-EXEC-R2, commit y push siguen **BLOQUEADOS**. |
| P1–P8 | Metodología | Según CR-026 §B. P7 se registra como satisfecha por `f77a382`. |

## Vigencia sobre decisiones anteriores

**DEC-013** (huecos como NaN, snapshot) se **extiende** sin sustituirse: los huecos originales conservan su semántica; la exclusión controlada es una categoría adicional, distinta y solo de desarrollo. DEC-025 (CR-023), DEC-026 (D_dev, Scope Freeze, reintentos D4) y las decisiones de CR-024/CR-025 no se modifican. Scope Freeze: este cambio es una excepción controlada y explícitamente autorizada.

## No autoriza

Implementación (CR026-IMPL-A/B, autorización separada), certificación independiente de la lista (CR026-QA), descarga real, SNAP-0001, D4-EXEC-R2, OOS, LOCKBOX, preregistro, evaluación confirmatoria, backtesting, D5–D7, P5, O3/O4, CONF-010, cambios de gates o de cierre de FEAT-016, migración o compatibilidad con 2.0.0, commit ni push. D4-SEC-01 y GOV-01 permanecen cerrados; RR-01, RR-02 y SEC-R1-04 siguen como obligaciones de G6.
