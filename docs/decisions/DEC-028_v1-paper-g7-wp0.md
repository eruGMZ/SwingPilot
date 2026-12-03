# DEC-028 — Primera versión operativa = Paper Trading + G7; autorización de WP-0

**Fecha:** 2026-12-02
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** respuestas del propietario en sesión (2026-12-02) a las preguntas §8.1, §8.2 y §8.7 de `harness/plans/SOW_v1_operativa.md`.
**Línea base:** `6fc60cc`; contrato v1.14. Esta decisión **no modifica el contrato ni decisiones históricas** y no requiere CR.

## Decisión

| N.º | Elemento | Decisión |
|---|---|---|
| 1 | Alcance de v1 (SOW §8.1) | La primera versión operativa de SwingPilot es **Paper Trading + G7**. Live Trading (IMPL-6) queda fuera de v1 y exige una DEC específica de cambio de modo. `SOW_v1_operativa.md` pasa de PROPUESTA a **documento de alcance vigente** de v1, subordinado al contrato y a las DEC. |
| 2 | WP-0 (SOW §8.2) | **AUTORIZADO**: verificación con evidencia de O3 y O4 (CONF-010) y QA independiente de esa evidencia. Solo lectura de código y registro documental; sin cambios de código. El cierre o mantenimiento de CONF-010 lo decide el propietario tras el QA. |
| 3 | Plan IMPL-4 (SOW §8.7) | El plan de IMPL-4 (registro de FEATs del Risk Manager) se redacta **solo después de WP-6** (cierre de IMPL-3). |
| 4 | Prioridad | Cerrar IMPL-3 (WP-0..WP-6). No abrir CRs salvo que un cambio contractual lo exija o bloquee el DoD de v1. |

## No autoriza

Habilitar el pipeline de evaluación, cerrar CONF-010, D5/D6, preregistro confirmatorio, OOS, LOCKBOX, WP-1..WP-9, IMPL-4/5/6, Live, credenciales privadas, órdenes reales, gasto de IA, cambios de gates, cierres de FEAT, commit ni push.

## Anexo — Resultado de WP-0 y autorización de la corrección O3/O4 (2026-12-02)

Evidencia y QA independiente: `harness/verification/WP-0_CONF-010_O3_O4_evidencia.md` (O3 y O4 **NO SATISFECHAS**, confirmado por QA independiente). Decisiones del propietario:

| N.º | Elemento | Decisión |
|---|---|---|
| 5 | Corrección O3/O4 | **AUTORIZADA sin CR** (cabe en contrato v1.14 como validación fail-closed): `begin_evaluation` exige el contenido de la configuración y el modelo de ejecución usados; rechaza sin escribir nada si el SHA-256 canónico del contenido no coincide con `model_config.config_sha256[config_id]` o si el modelo de ejecución/costes no coincide con `execution_model`/`costs` congelados. Sin campos nuevos en `CONFIGURATION_EVALUATED`. Implementa Sonnet implementer; QA independiente posterior; sin commit. |
| 6 | Preregistros exploratorios | `config_sha256` **opcional**. Sin hash declarado, la repetición de un par ya contado se **rechaza** (fail-closed). Sin CR. |
| 7 | Riesgo residual | Llamadas directas a `run_backtest` fuera del pipeline: **aceptado como riesgo procedimental**; se documentará al resolver CONF-010. Sin cambios en `backtest.py`. |

No autoriza: cerrar CONF-010 (decisión posterior del propietario tras QA), habilitar el pipeline, cambios de contrato, commit ni push.

## Anexo — Cierre de CONF-010 (2026-12-02)

| N.º | Elemento | Decisión |
|---|---|---|
| 7 (ampliado) | Riesgo residual | Sustituye el alcance del punto 7: se acepta como riesgo procedimental que **ninguna evaluación posterior a la compuerta de datos** (incluidas llamadas a `run_backtest`) quede vinculada por código al contenido o al modelo de ejecución/costes declarados. También se acepta que `UsageBinding` es un control en proceso que no impide el uso deliberado de la credencial privada. |
| 8 | CONF-010 | **RESOLVED** tras WP-0-FIX y QA independiente CONFORME CON OBSERVACIONES (`harness/verification/WP-0_CONF-010_O3_O4_evidencia.md`). Pipeline de evaluación de investigación habilitado **solo para Train+Val**. |
| 9 | Commit | Autorizado un commit de WP-0 en `develop`, sin push. |

Sigue sin autorizar: OOS, LOCKBOX, D5/D6, preregistro confirmatorio, cierre de FEAT, cambios de gates, IMPL-4/5/6, Live y push.
