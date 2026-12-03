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
