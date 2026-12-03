# WP-0 — Evidencia de O3 y O4 (CONF-010)

**Fecha:** 2026-12-02
**Autoridad:** DEC-028 (WP-0 autorizado). Base `6fc60cc`; contrato v1.14.
**Elaboración:** Orquestador (swingpilot-61) con exploración de solo lectura de Haiku explorer; citas comprobadas contra el código por el Orquestador.
**Estado:** PENDIENTE de QA independiente (Opus decision manager). No es cierre de CONF-010; lo decide el propietario.

## Fuente de las obligaciones

`implementation/conflict_register.md:185` (decisión del propietario, 2026-11-25): CONF-010 OPEN, MEDIUM, con dos obligaciones previas a la habilitación del pipeline de evaluación de investigación:

- **O3:** verificar la contabilidad de los escenarios de coste.
- **O4:** verificar que las modificaciones sustantivas de una configuración no puedan tratarse como repeticiones idénticas bajo un `config_id` existente.

No confundir con O1–O4 de ORQ-017-01 (`harness/verification/IMPL-3_QA_ronda2.md:275`) ni con QA-CR020-O3/O4 (`harness/verification/IMPL-3_CR-020_QA_independiente.md:101,108`), que son elementos distintos.

## O3 — Contabilidad de escenarios de coste

| Aspecto | Evidencia |
|---|---|
| Regla aprobada | Excluir escenarios puros de coste y corridas idénticas **solo si no introducen selección adicional** (`conflict_register.md:179`). |
| Mecanismo | El conteo `E` es el número de pares lógicos `(experiment_id, config_id)` con `CONFIGURATION_EVALUATED` (`src/swingpilot/research/experiments.py:918,930`). Solo cuenta lo que pasa por `begin_evaluation` (`preregistration.py:378`). |
| Prueba | `tests/unit/test_trials_accounting.py:163-169`: un escenario de coste usado para seleccionar, si se registra como configuración propia, suma. |
| Hueco | Que un escenario de coste no registrado no intervenga en la selección **depende de quien llama**; ningún mecanismo lo impone (`IMPL-3_CR-020_QA_independiente.md:103`). No hay prueba de rechazo. |

**Veredicto del Orquestador: NO SATISFECHA.** La contabilidad es correcta para lo registrado, pero la exclusión es por convención, no por construcción (fail-open).

## O4 — Modificación sustantiva bajo un `config_id` existente

| Aspecto | Evidencia |
|---|---|
| Mecanismo | `begin_configuration_evaluation` es idempotente por par lógico; las copias no suman (`experiments.py:1361-1377`); la deduplicación es por par (`experiments.py:918`). El registro no contiene huella del contenido de la configuración. |
| Vinculación existente | Un preregistro **confirmatorio** exige `model_config.config_sha256` con un SHA-256 por configuración planificada (`src/swingpilot/research/boundary.py:396-401`; pruebas `tests/unit/test_cr023_b3_preregistration.py:81,351,407-410`). |
| Hueco | (1) Ningún punto de evaluación compara el contenido evaluado con ese `config_sha256`. (2) Los preregistros exploratorios (piloto Train) no lo exigen. (3) La única prueba de repetición cubre corridas idénticas (`test_trials_accounting.py:153-158`). CR-023 §C.4.1 p. 5 (`CR-023…md:109`): implementar el almacén de preregistros no satisface O4. |

**Veredicto del Orquestador: NO SATISFECHA.** Un cambio sustantivo bajo el mismo `config_id` se deduplicaría como repetición idéntica sin detección.

## QA independiente (Opus decision manager, 2026-12-02, solo lectura, base `6fc60cc`)

**Veredicto: CONFIRMA O3 y O4 NO SATISFECHAS**; citas verificadas. Complementos (comprobados por el Orquestador):

- **O3, control omitido:** `candidate_selection_rule` solo admite configuraciones planificadas (`preregistration.py:100-119`) y una desviación de la regla deja el resultado INCONCLUSIVE (`preregistration.py:845-856`): un escenario de coste no registrado no puede ser seleccionador formal.
- **O3, hueco adicional:** `run_backtest` acepta cualquier `ExecutionModel` (`backtest.py:169`); la compuerta de datos solo comprueba el par (`partitions.py:266-283`); `execution_model` y `costs` congelados (`preregistration.py:47-48`) no se contrastan con el modelo usado.
- **CR:** no requieren CR (a) rechazar una evaluación cuyo contenido no coincide con el `config_sha256` congelado (CR-020 §C; REQ-G-103), (b) exigir que el modelo de ejecución usado coincida con `execution_model`/`costs` congelados (REQ-G-103; TC-ML-020), (c) hacerlo en memoria, sin campos nuevos en `CONFIGURATION_EVALUATED`. **Sí requiere CR** hacer obligatorio `config_sha256` en preregistros exploratorios (REQ-G-103 lo exige solo a confirmatorios). Alternativa sin CR: declaración opcional y, sin hash declarado, rechazo de la repetición de un par ya contado.
- **Riesgo residual:** llamadas a `run_backtest` fuera del pipeline (procedimental).

## WP-0-FIX — Corrección fail-closed (DEC-028 anexo 5-7; sin commit)

**Implementación:** Sonnet implementer; ajustes del Orquestador (decisión (b), comprobación bajo bloqueo, credencial `UsageBinding`).

- `preregistration.py` `begin_evaluation`: exige `config_content`, `execution_model` y `costs`; `_usage_binding_error` rechaza sin escribir si el SHA-256 canónico no coincide con `config_sha256` declarado o si modelo de ejecución/costes difieren de los congelados (O3/O4).
- `experiments.py`: credencial en proceso `UsageBinding` (`_USAGE_BINDING_KEY`, patrón `FreezeCheck`, guarda estática); `begin_configuration_evaluation` rechaza, como primera instrucción y sin escribir, toda llamada sin ella. Sin hash declarado, la repetición de un par **ya certificado** se rechaza bajo el bloqueo del registro (sin carrera).
- **Decisión (b) del Orquestador:** la reconciliación CR-021 de una persistencia incierta (par sin certificar, datos bloqueados) sigue permitida: no se ha evaluado nada, así que el contenido de la reconciliación es el primero evaluable.
- **Cambio de comportamiento registrado:** tras un éxito, repetir sin hash declarado ya no es éxito idempotente (CR-021 §D.4) sino rechazo. REQ-G-P17 cita solo CR-021 §D.1/F.1/F.8; cubierto por DEC-028 anexo 6; sin CR (QA).
- Sin campos nuevos en `CONFIGURATION_EVALUATED`; contrato v1.14 sin cambios.

**Evidencia:** `pytest tests/unit tests/security` → 1898 passed (reproducido por QA); `validate_gates/manifest/requirements` exit 0. Mutaciones: guardas de hash, `execution_model`, costes y repetición → 1 fallo cada una; credencial desactivada → 4; rama de hash declarado → 1. Pruebas nuevas: `test_trials_accounting.py` (O3/O4, credencial, guarda estática, decisión (b), `ExecutionModel` real) y `test_cr023_b3_preregistration.py` (piloto exploratorio sin hash).

**QA independiente (Opus decision manager):** ronda 1 **NO CONFORME** (elusión por llamada directa al registro); ronda 2 **CONFORME CON OBSERVACIONES**. Observaciones: (O1) control en proceso, no impide el uso deliberado de la credencial privada; (O2) aserciones intermedias de la decisión (b) y del piloto — **atendida**; (O3) pendiente del propietario: ampliar el riesgo residual del anexo 7 a toda evaluación posterior a la compuerta; (O4) `TEST_BINDING` de nivel registro no ejercita la guarda de repetición (la cubren las pruebas O4).

## Consecuencia

Con WP-0-FIX, O3 y O4 se satisfacen por construcción en proceso; el cierre de CONF-010 queda a decisión del propietario con los riesgos residuales O1 y O3. Texto original de esta sección:

CONF-010 no puede cerrarse con la evidencia actual. El cierre requiere un control fail-closed para O3 y O4 (implementación + pruebas + QA independiente). Pendiente de QA: si ese control cabe en el contrato v1.14 (validación adicional) o exige CR.
