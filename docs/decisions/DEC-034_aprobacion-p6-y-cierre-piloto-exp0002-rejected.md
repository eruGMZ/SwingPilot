# DEC-034 — Aprobación de P6 y estado terminal del piloto TF H4 (EXP-0002 → REJECTED)

**Fecha:** 2026-12-03
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** respuesta del propietario en sesión (2026-12-03): «Approve P6 → REJECTED».
**Línea base:** `e11e8af`; contrato v1.14; DEC-030 §A; DEC-033. **No modifica el contrato.**

## Evidencia

- Informe `harness/verification/WP-2_EXP-0002_informe_train.md` y datos `WP-2_EXP-0002_resultados.json` (reproducibles con `--metrics-only`, sin escrituras en el registro; código `src/` en `e766e7d`).
- QA independiente («Opus decision manager»): ronda 1 NO CONFORME (F1: calentamiento no consecutivo); corrección; ronda delta CONFORME CON OBSERVACIONES (O-a, O-b atendidas por el Orquestador).
- Ventana efectiva 2017-10-10T04:00Z → 2024-03-15T00:00Z (77.14 meses), solo Train de SNAP-0001.
- `r` (op./mes, IC 95% Garwood): A 3.15 (2.77–3.57), B 3.84 (3.41–4.30), C 4.12 (3.68–4.60), D 1.98 (1.68–2.32). A tiene 243 operaciones cerradas (≥ 30).
- P6: operaciones `gap_affected` A 6, B 7, C 6, D 9; cuota de R neto 9.9 / 12.5 / 20.9 / 23.9 % (|R|: 2.9 / 3.3 / 2.6 / 8.7 %).

## Decisión

1. **Plan P6 APROBADO** (CR-026 §I; DEC-030 §A).
2. Por la regla preregistrada (A ≥ 30 operaciones y P6 aprobada), el piloto pasa a **REJECTED**, estado terminal del piloto de tasa; nunca APPROVED. No es un juicio de rentabilidad.
3. `r_A = 3.15` op./mes (IC 2.77–3.57) queda como producto del piloto para el diseño confirmatorio (D6, DEC-030 §B). Las métricas de rentabilidad son solo descriptivas.

AUTORIZA: EXP-0002 REJECTED

## No autoriza

Walk-Forward, Validation, OOS, LOCKBOX, preregistro confirmatorio, gasto de IA, Paper, Live, cambios de contrato o gates, push. El commit en `develop` queda autorizado.
