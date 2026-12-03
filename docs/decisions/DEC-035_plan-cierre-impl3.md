# DEC-035 — Plan de cierre de IMPL-3: recortes, criterios definitivos y corrida LLM real de FEAT-022

**Fecha:** 2026-12-03
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** respuestas del propietario en sesión (2026-12-03) a cuatro preguntas del Orquestador, sobre el inventario de brechas de IMPL-3 en `8abe699`.
**Línea base:** `8abe699`; contrato v1.14; SOW v1 §3B; DEC-017; DEC-018. **No modifica el contrato** ni requiere CR.

## 1. FEAT-018 — cierre con `UNCLASSIFIED` (recorte aprobado)

FEAT-018 puede cerrar en IMPL-3 emitiendo `UNCLASSIFIED` mientras no haya parámetros aprobados (DEC-018; SOW §3B: «etiqueta aprobada o `UNCLASSIFIED`»). La justificación con Train de nombres, cortes, ventana, histéresis y persistencia (AC-018-2, parte de parámetros; AC-018-6) queda **diferida como deuda de v1**, no como requisito de cierre de IMPL-3. El régimen solo informa (AC-018-5); ninguna estrategia del piloto lo declara.

## 2. FEAT-022 AC-022-6 — implementar el libro y una corrida real

- **Autorizado:** implementar el libro propio de FEAT-022 (tope incremental USD 0.50, aviso USD 0.40, bloqueo USD 0.50, reserva atómica por ciclo antes de lanzarlo que cubre las llamadas paralelas de la Fase 3, la síntesis y 1 reintento por llamada; además del tope mensual de USD 5, DEC-017 Q47), con pruebas de transporte sintético y QA independiente.
- **Autorizada una (1) corrida real** del ciclo E1..E9 con LLM, **después** de la QA del libro, con gasto máximo USD 0.50 aplicado por el propio libro. Modelos y effort sin cambios (AC-022-7). Cualquier corrida adicional requiere petición expresa del propietario.

## 3. Criterios definitivos y Walk-Forward

1. Los criterios de aceptación de FEAT-017..022 marcados «DEFINITIVOS PROPUESTOS — pendientes de revisión del propietario» quedan **APROBADOS como definitivos** en su redacción vigente (contrato v1.14).
2. FEAT-017 puede cerrar **sin corrida real de Walk-Forward**: AC-017-11 lo declara «permitido», no exigido; el mecanismo de AC-017-5 se acredita con pruebas.

## 4. Plan de cierre (autorizado)

1. Conciliación documental de `feature_list.json` (estados obsoletos de CR-023/024/025 frente a git y QA-FINAL-R1). Orquestador.
2. QA independiente consolidada de cierre («Opus decision manager»): cada AC de FEAT-017..022 frente a pruebas y evidencia en HEAD.
3. Correcciones solo de las brechas que la QA identifique («Sonnet implementer») y reverificación.
4. Reevaluación de G4 con alcance IMPL-3; aprobación del cierre por el propietario; commit en `develop`, sin push.

## No autoriza

OOS, LOCKBOX, Walk-Forward real, preregistro confirmatorio, más de una corrida LLM real, cambios de modelos o effort, IMPL-4/5, Paper, Live, cambios de contrato, push. Los cambios de status de FEAT a DONE requieren la aprobación final del propietario (paso 4).

## Anexo — Libro de AC-022-6: tope de salida y aclaraciones (2026-12-03)

El implementador se detuvo antes de escribir código: con `provider.MAX_TOKENS = 16000` (valor de implementación, no contractual) y 1 reintento por llamada, el peor caso de un ciclo es ≈ USD 0.585 > 0.50, por lo que un libro correcto rechazaría todo ciclo.

| N.º | Elemento | Decisión |
|---|---|---|
| 1 | Tope de salida (propietario) | **8000 tokens de salida por llamada solo en corridas reales controladas por el libro** (máximo observado: Haiku 5816, Sonnet 2186). Una respuesta truncada (`max_tokens`) es Fail-Closed: error estructurado, sin propuesta. Modelos y effort sin cambios; el valor por defecto de 16000 no cambia fuera del libro. |
| 2 | Alcance del tope de USD 0.50 (Orquestador, lectura literal de DEC-017 Q47: «límite incremental de USD 0.50 para las llamadas experimentales de IA de IMPL-3») | **Acumulado** durante toda la vida del libro de IMPL-3; no se reinicia por corrida. |
| 3 | Aviso USD 0.40 (Orquestador) | Sobre gasto liquidado **más** reservas en curso (conservador); el bloqueo también, como en `budget.py`. |
| 4 | Tope mensual (Orquestador) | Comprobación de margen mensual a nivel de ciclo en el momento de la reserva (adición de solo lectura a `AIBudget`), además de las reservas por llamada existentes. |

## Anexo — Resultado de la QA consolidada de cierre (2026-12-03)

QA independiente («Opus decision manager», `harness/verification/IMPL-3_QA_cierre.md`): FEAT-017..022 **CONFORME CON OBSERVACIONES**; ninguna GAP-CODE. Decisiones del propietario sobre sus observaciones:

| N.º | Elemento | Decisión |
|---|---|---|
| 5 | O-18a / QAC-05 (FEAT-018) | El recorte de §1 **cubre también la implementación del clasificador de volatilidad D1** y su prueba de truncado: deuda de v1 junto con los parámetros. FEAT-018 cierra con la rama `UNCLASSIFIED`, el protocolo `RegimeSpec` y sus pruebas. |
| 6 | O-22a / QAC-07 (AC-022-4) | **Añadir el SHA-256 del manifiesto de la snapshot a `data_refs`** junto a `snapshot_id`, para que la propuesta sea verificable sin el almacén. Corrección autorizada dentro del paso 3. |

QAC-01 (prueba de `strategy_version` en AC-021-2) y la prueba de integración del ciclo con velas de SNAP-0001 (solo `train_val`) y agentes con fixtures (§3 d.4) se ejecutan en el paso 3. QAC-02..06 son conciliaciones documentales del Orquestador.

**Aclaración del punto 6 (Orquestador, 2026-12-03):** añadir el hash dentro de `data_refs` modificaría el esquema contratado de CR-018 B.0 (`implementation/api_contracts.md:307`; `_DATA_REF` con `additionalProperties: false`) y exigiría CR. Para no abrir una CR innecesaria, el SHA-256 del manifiesto se registra **fuera del payload contratado**: en el `CycleReport` (`snapshot_binding`: `correlation_id`, `snapshot_id`, `manifest_sha256`), vinculado por `correlation_id` al `snapshot_id` de `data_refs`; todas las superficies del EventStore son contratadas, por lo que no se escribe allí. La corrida real persiste el `CycleReport` en su archivo de resultados. La propuesta queda verificable sin el almacén. Sin cambio de contrato.

**Ratificación del propietario (2026-12-03):** acepta el registro del SHA-256 del manifiesto en `CycleReport.snapshot_binding` sin CR.
