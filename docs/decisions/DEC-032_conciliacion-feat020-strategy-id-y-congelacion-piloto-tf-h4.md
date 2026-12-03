# DEC-032 — Conciliación documental de FEAT-020/017, `strategy_id` del piloto TF H4 y autorización de congelación

**Fecha:** 2026-12-03
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** respuestas del propietario en sesión (2026-12-03) a cuatro preguntas del Orquestador.
**Línea base:** `e766e7d`; contrato v1.14; DEC-029, DEC-030, DEC-031. **No modifica el contrato** ni requiere CR.

## 1. Conciliación de `feature_list.json` (v1.27.2) — APROBADA

- FEAT-020: `blocked_by` vacío; AC-020-8 pasa a `engines_covered` con la evidencia de DEC-031 (aceptación del propietario, 1939 pruebas, QA independiente en 2 rondas).
- FEAT-017: `blocked_by` vacío. Las condiciones (a) D1, (b) D3/I1 y (c) D4/I2 de AC-017-10 se cumplen; la congelación del punto 3 es la evidencia que cierra el criterio.
- **Ningún status cambia.** FEAT-017..022 siguen IN_PROGRESS (p. ej., AC-020-2 de CR-023/CR-025 sin verificación independiente; AC-017-11 depende de WP-2).

## 2. Identificador y versión — CONFIRMADOS

`strategy_id` = `TF_H4_<config_id>` (`TF_H4_A`, `TF_H4_B`, `TF_H4_C`, `TF_H4_D`); versión `0.1.0` (`src/swingpilot/research/tf_h4.py:179-184`).

## 3. Congelación del preregistro del piloto TF H4 — AUTORIZADA

Ejecutar los pasos 4–9 de §8 de `harness/plans/WP-1_TF_H4_preregistro_borrador.md`:

1. Crear el experimento (IDEA → DESIGN) con ID `EXP-0002`.
2. Componer el contenido con todos los `REQUIRED_FIELDS` y P30–P32; vincular el manifiesto de SNAP-0001 (`verify_snapshot` exit 0, hashes idénticos a D4-CLOSE).
3. Calcular los `config_sha256` definitivos sobre el contenido final (esquema DEC-031 §1) y declararlos en `model_config`; `execution_model`/`costs` = P19–P21; convención de siembra de Wilder declarada (DEC-031, anexo de aceptación).
4. `freeze()` → SHA-256; almacén `research/preregistrations/<eid>/<sha256>.json`.
5. Transición a PREREGISTERED con ET-1, `trials_accounting` (`N_pre = 12`) y `candidate_selection_rule`.
6. Revisión del Orquestador y commit en `develop`, sin push.

## No autoriza

WP-2 (backtest de Train, Walk-Forward): **el propietario decidirá tras revisar el preregistro congelado**. Tampoco: lectura de velas de Validation, OOS o LOCKBOX; preregistro confirmatorio; gasto de IA; Paper; Live; cambios de contrato o de gates; push.
