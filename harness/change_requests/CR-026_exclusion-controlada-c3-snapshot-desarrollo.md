# CR-026 — Exclusión controlada C3_EARLY_CLOSE en la snapshot de desarrollo D4 (contrato v1.14; esquema de manifiesto 2.1.0)

**Fecha:** 2026-11-28
**Estado:** **APROBADA por el propietario (2026-11-28; CR026-CONTRACT, Resoluciones A–H y P1–P8) y APLICADA solo contractualmente** (contrato v1.14; `feature_list.json` v1.26.0). **No hay implementación funcional**: el código vigente solo soporta el esquema de manifiesto 2.0.0 y el contrato v1.13; ninguna parte de este texto afirma que el tiempo de ejecución ya admita v1.14 o 2.1.0. Sin commit ni push.
**Línea base:** `f77a382` (aceptada por el propietario como línea base consolidada oficial). Rama `develop`.
**Origen:** perfil histórico D4-DATA-PROFILE (`implementation/d4_profile_evidence.md`), fallo `BUILD_REJECTED` de D4-EXEC-01 (evidencia `24c7dd75…eb12`) y resoluciones P1–P8 aprobadas como diseño.
**Vinculada a:** DEC-013/CR-013, DEC-025/CR-023, DEC-026, CR-024, CR-025; REQ-G-070, REQ-G-097, REQ-G-103, REQ-G-109; AC-015-4; TC-ML-017.
**Alcance:** intervención **documental y contractual**. Scope Freeze activo, con este cambio controlado explícitamente autorizado.
**Fuera de alcance (conservado):** implementación funcional (CR026-IMPL-A/B, autorización separada), descargas reales, D4-EXEC-R2 (**BLOQUEADA**), SNAP-0001 (no existe), OOS/LOCKBOX, backtesting, D5–D7, P5 de CR-021, O3/O4, CONF-010, cambios de gates, commit y push. Copilot inactivo; único escritor autorizado.

---

## A. Resoluciones A–H del propietario (vinculantes)

| ID | Resolución |
|---|---|
| A | Aceptar `f77a382` como línea base consolidada oficial. |
| B | Autorizar CR026-CONTRACT como intervención solo documental y contractual. |
| C | Registrar CR-026 y DEC-027, contrato v1.14 y esquema contractual de manifiesto 2.1.0. |
| D | Exigir coincidencia exacta de las 36 anomalías C3 y fallo cerrado ante cualquier discrepancia. |
| E | Conservar las restricciones estrictas de OOS, LOCKBOX, contexto, PAPER y LIVE. |
| F | Reabrir formalmente FEAT-015 (P8); conservar FEAT-016 DONE y su revalidación aceptada. |
| G | 10K tokens objetivo, Sonnet Medium, cero subagentes. |
| H | Implementación funcional, descargas reales, D4-EXEC-R2, commit y push siguen bloqueados. |

## B. Resoluciones P1–P8 (aprobadas) y su traza

| ID | Resolución | Dónde se materializa |
|---|---|---|
| P1 | Exclusión C3 controlada, solo durante la construcción de snapshot de **desarrollo** D4 expresamente autorizada; las velas excluidas son huecos NaN explícitos en la rejilla esperada; sin reparar `close_time`, interpolar OHLCV, sintetizar precios ni eliminar ranuras en silencio. | §C, §D; REQ-G-109 |
| P2 | Lista permitida exacta (1d 1, 4h 21, 1h 14 = 36) y coincidencia del conjunto completo observado; cualquier anomalía nueva, cambiada, ausente, duplicada o inesperada rechaza la construcción; los agregados no bastan. | §C, §E |
| P3 | Trazabilidad en el manifiesto; conserva Parquet y `canonical-content-v1`; campos `original_gaps`, `excluded_early_close`, `nan_slots`, evidencia determinista y digest ligados a la identidad de la snapshot y al preregistro. | §F; `api_contracts.md` §B.9 |
| P4 | Contrato v1.14 y esquema 2.1.0; no se afirma soporte en ejecución. | este documento; cabeceras `implementation/*.md` |
| P5 | Ninguna exclusión controlada en OOS, LOCKBOX, contexto reservado, PAPER ni LIVE; la validación estricta de `Candle` es el valor por defecto. | §D (E7), §G |
| P6 | La incertidumbre de velas ausentes y excluidas se evalúa antes de acreditar rendimiento en D5/D6. | §I |
| P7 | Satisfecha por las correcciones consolidadas de valores finitos e integridad en `f77a382` (D4-FINITE-FIX, D4-INTEGRITY-HARDENING). No se duplica ni reabre trabajo de seguridad aceptado. | §H |
| P8 | FEAT-015 reabierta con el vocabulario vigente (IN_PROGRESS); FEAT-016 conserva DONE. | §J |

## C. Política `C3_EARLY_CLOSE_DEV_ALLOWLIST_V1`

Excepción **estrecha** a la construcción de la snapshot de desarrollo; no relaja la validación general de `Candle`. Una fila es elegible solo si cumple **todas**:

- **E1** Autorización D4 de desarrollo explícita y vigente (la misma cadena de DEC-026 §D: `--confirm`, referencia de autorización, entorno libre de credenciales); `kind: development`.
- **E2** Intervalo correcto; `open_time` alineado y único por (`interval`, `open_time`).
- **E3** Estructura cruda requerida y campos numéricos validados: OHLCV **finito** (NaN o ±infinito, también parcial, rechaza).
- **E4** La vela ya está cerrada según el límite de tiempo del servidor aplicable (cierre esperado ≤ hora del servidor).
- **E5** El **único** fallo de validación es `C3_EARLY_CLOSE` (`close_time` reportado ≠ `open_time + intervalo − 1`); un fallo adicional de cualquier otro predicado rechaza.
- **E6** `open_time ≤ reported_close_time < expected_close_time` (`deviation_ms < 0`).
- **E7** Ninguna exclusión de borde ni de la última vela requerida: no puede ser la primera ni la última ranura esperada del rango por intervalo; se conservan `require_end` y las garantías de ventana esperada. La política **no** se aplica a particiones o snapshots `evaluation`, `context`, `oos` ni `lockbox`, ni a PAPER ni a LIVE.
- **E8** Coincidencia **exacta** con un registro de la lista permitida (los seis campos).

No se redefinen los predicados de `Candle` ni se sustituye el cierre esperado para validar una fila rechazada. Toda anomalía no elegible sigue fallando cerrado.

## D. Lista permitida y reglas de rechazo

- **Fuente:** `implementation/d4_profile_c3_allowlist_candidate.jsonl` (36 líneas, 6153 bytes), SHA-256 completo `0f251a400f1535ed483032d098865f4c937a5f0fa1d31d513482203de973c3dd`; se verifica antes de usarla. El archivo original y su procedencia se conservan sin cambios ni reubicación. Subdigests: 1h `d48f24d7…d56a`, 4h `a381e357…dc0f`, 1d `72009e25…7480`.
- **Registro:** `interval`, `open_time`, `reported_close_time`, `expected_close_time`, `deviation_ms`, `reason_code` (`C3_EARLY_CLOSE`). Serialización canónica existente: JSON con claves ordenadas, separadores `(",", ":")`, solo ASCII, enteros decimales, `\n` por línea, UTF-8; orden (milisegundos del intervalo ascendente, `open_time` ascendente).
- **Estado de la evidencia:** `open_time` y `deviation_ms` son **evidencia observada** (recuperada de la salida capturada); `reported_close_time` y `expected_close_time` son **derivados** aritméticamente; los hashes de fila cruda son **evidencia futura de construcción** (§F). Las filas OHLCV crudas **no** están en la lista recuperada; no se fabrican hashes de fila ni se afirma certificación independiente.
- **Certificación independiente de la lista:** requisito de **CR026-QA** (no realizada).
- **Rechazo de la construcción (fail-closed)** ante: anomalía C3 observada no incluida en la lista; registro de la lista no observado (ausente); registro con cualquier campo distinto; registro duplicado (en la lista o en lo observado); superación o déficit de los topes por intervalo (1d = 1, 4h = 21, 1h = 14); anomalía no C3 o fallo múltiple; OHLCV no finito; exclusión de borde o de última vela; digest de la lista ≠ constante aprobada; falta de autorización de desarrollo; uso fuera de `kind: development`. **Los conteos agregados no bastan**; los topes por intervalo son condición adicional, no sustituto de la coincidencia exacta.
- Los **huecos originales** (perfil histórico: 0/17/132 = 149) conservan su estatus de observación: su agregado **no** es un requisito de elegibilidad codificado en duro. Solo el conjunto C3 exacto es vinculante.

## E. Perfil histórico (observación; no resultado garantizado)

| Intervalo | Esperadas | Recibidas | Válidas | C3 | Huecos originales |
|---|---|---|---|---|---|
| 1d | 3363 | 3363 | 3362 | 1 | 0 |
| 4h | 20178 | 20161 | 20140 | 21 | 17 |
| 1h | 80712 | 80580 | 80566 | 14 | 132 |
| Total | 104253 | 104104 | 104068 | 36 | 149 |

Ranuras no disponibles bajo la política propuesta: 185 (149 + 36). No se afirma que el mantenimiento del exchange causara las anomalías.

## F. Esquema de manifiesto 2.1.0 (resumen; especificación completa en `api_contracts.md` §B.9)

- Se conserva el diseño Parquet, `canonical-content-v1` y la semántica de `sha256`, `rows` y `gaps` (`gaps` = **total** de ranuras NaN).
- Por intervalo se añaden `original_gaps`, `excluded_early_close` y `nan_slots`, con `nan_slots = original_gaps + excluded_early_close` y `gaps == nan_slots`.
- Nuevo objeto de nivel superior `exclusion_policy` = `{policy_id, allowlist_sha256, exclusions_digest, exclusions[]}`; `policy_id ∈ {NONE, C3_EARLY_CLOSE_DEV_ALLOWLIST_V1}`.
- Las snapshots de evaluación y toda construcción sin autorización de exclusión declaran `NONE` con `exclusions = []` y `excluded_early_close = 0`.
- Validación exacta de versión (sin alias, migración ni compatibilidad con 2.0.0 sin aprobación expresa del propietario).
- Ligadura a la identidad de la snapshot y al preregistro (REQ-G-103), no solo recomputable: ver §B.9.5 de `api_contracts.md`.

## G. Fronteras conservadas (P5)

REQ-G-070 (solo velas cerradas, validación en vivo) y REQ-G-097 (recuperación WebSocket/REST y fallo cerrado) **no cambian**; la política no se invoca desde ninguna ruta de datos en vivo. La elegibilidad confirmatoria, el consumo, la autorización, el sellado y los controles de sistema de archivos aceptados no se debilitan. Ningún acceso nuevo a OOS o LOCKBOX.

## H. P7 — Integridad numérica independiente

Satisfecha por `f77a382` (D4-FINITE-FIX: OHLCV finito y filas NaN de cinco campos; D4-INTEGRITY-HARDENING: lectura única con SHA-256 y `check_row_integrity`). D4-SEC-01 y GOV-01 permanecen **cerrados**; RR-01, RR-02 y SEC-R1-04 permanecen como obligaciones de G6.

## I. Obligación de evaluación de incertidumbre en D5/D6 (P6)

Antes de acreditar rendimiento (D5/D6), el diseño de backtesting evaluará y documentará el efecto de las ranuras NaN (originales y excluidas) sobre: posiciones abiertas que cruzan una ranura ausente; observación de stops y objetivos durante ranuras ausentes (un stop no observado **no** se trata como supervivencia); estimaciones de rendimiento y su sensibilidad. Prohibido: descartar en silencio resultados inciertos, tratar stops no observados como éxito, introducir un modelo de peor caso no aprobado o modificar la lógica de backtesting en este cambio. El método y los umbrales requieren aprobación separada del propietario.

## J. Ciclo de vida de features (P8)

- **FEAT-015: DONE → IN_PROGRESS** (reapertura focalizada; condición `reopening_conditions[0]`, «una CR futura aprobada que modifique … REQ-G-109 o cualquier criterio AC-015-*»). Criterios reabiertos: **AC-015-4** (enmendado) y **AC-015-10** (nuevo). El DONE histórico bajo v1.13 (D3-CLOSE) se conserva como registro. Condición de restauración: implementación de CR026-IMPL-A/B, verificación independiente (CR026-QA) y aprobación expresa del propietario.
- **FEAT-016: DONE** (sin cambios), con su revalidación independiente aceptada. Regresión focalizada adicional requerida: los criterios AC-016-* de velas cerradas y resincronización deben seguir pasando sin modificación (TC-ML-031 §regresión); no se reabre ni se altera ningún otro estado.

## K. Requisitos y criterios modificados

- **REQ-G-109:** aclara la exclusión controlada de desarrollo frente al comportamiento original de velas ausentes; manifiesto 2.1.0.
- **REQ-G-103:** el preregistro registra y liga `policy_id`, `allowlist_sha256`, `exclusions_digest` y los tres conteos por intervalo.
- **REQ-G-070, REQ-G-097:** sin cambios (verificado).
- **DEC-013:** se **extiende** (diseño de huecos como NaN) sin sustituirla; nota de vigencia en DEC-027.
- **AC-015-4** enmendado; **AC-015-10** nuevo; **TC-ML-017** ampliado y **TC-ML-031** nuevo (`test_plan.md`). Fase 1 de `data_flow.md`: ruta de exclusión controlada (solo investigación) y sus fronteras.

## L. Plan de implementación propuesto (requiere autorización separada)

- **CR026-IMPL-A (núcleo y manifiesto):** carga y verificación de la lista (digest y coincidencia exacta), política E1–E8 en la construcción de desarrollo, ranuras NaN explícitas, contabilidad `original_gaps`/`excluded_early_close`/`nan_slots`, esquema 2.1.0 (escritura, validación estricta, rechazo de versión 2.0.0), `exclusion_policy` y digest, hash de fila cruda en construcción, pruebas unitarias TC-ML-017/031 (a–h, j–l).
- **CR026-IMPL-B (ligaduras y regresión):** ligadura con el preregistro (REQ-G-103) y la identidad de snapshot, política `NONE` en evaluación, verificación de manipulación y de reversión de snapshot, regresiones (FEAT-016, sellado, seguridad de sistema de archivos, OOS/LOCKBOX), documentación de procedimiento D4-EXEC-R2.
- **CR026-QA** (independiente): certificación de la lista permitida y revisión de ambas.
- D4-EXEC-R2 permanece **BLOQUEADA** hasta completar IMPL-A, IMPL-B, QA y autorización expresa del propietario.

## M. Puntos señalados al propietario (no decididos silenciosamente)

1. **Nombre `C3_EARLY_CLOSE_DEV_ALLOWLIST_V1`** y la ubicación de `exclusion_policy` son propuestas de nomenclatura/colocación; no cambian el diseño aprobado, pero se piden confirmar en CR026-QA.
2. **Ligadura de identidad:** se usa el `manifest_sha256` ya existente en el preregistro más la comparación explícita de `policy_id`, `allowlist_sha256` y `exclusions_digest`; no se introduce un identificador de snapshot nuevo.
3. **Sin compatibilidad 2.0.0:** las snapshots 2.0.0 existentes (solo sintéticas) no se validan bajo 2.1.0 ni se migran; cualquier migración exige aprobación expresa.
