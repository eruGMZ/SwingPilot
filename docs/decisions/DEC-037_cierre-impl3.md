# DEC-037 — Cierre de IMPL-3 «Integración cuantitativa»

**Fecha:** 2026-12-03
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** respuesta del propietario en sesión (2026-12-03): «Approve IMPL-3 closure».
**Línea base:** `b50ef83`; contrato v1.14; DEC-017, DEC-018, DEC-032..036. **No modifica el contrato.**

## Evidencia

- QA independiente consolidada de cierre: FEAT-017..022 CONFORME CON OBSERVACIONES, sin GAP-CODE (`harness/verification/IMPL-3_QA_cierre.md`).
- QA independiente del libro AC-022-6: CONFORME CON OBSERVACIONES tras tres correcciones (`harness/verification/IMPL-3_QA_AC-022-6.md`).
- G4 reevaluado con alcance IMPL-1..3: **PASS CON OBSERVACIONES** (`harness/verification/IMPL-3_G4_reevaluacion.md`); `pytest tests/unit tests/security tests/integration` en archivo limpio de `b50ef83` → 2002 passed, 5 skipped (live opt-in).
- Piloto TF H4: EXP-0002 PREREGISTERED → REJECTED (DEC-032..034); `r_A` = 3.15 op./mes.
- Corrida LLM real FEAT022-R1 (DEC-036): USD 0.0329644; síntesis `INSUFFICIENT_INFO` → sin propuesta (Fail-Safe).

## Decisión

1. **FEAT-017, FEAT-018, FEAT-019, FEAT-020, FEAT-021 y FEAT-022: DONE.** IMPL-3 queda **CERRADA**.
2. **QA3E-01** (FEAT-021, CR-019/DEC-020): visto bueno del propietario.
3. **G4:** PASS con alcance IMPL-1 + IMPL-2 + IMPL-3.

## Deuda y dependencias registradas

- **Deuda de v1 (DEC-035 §1 y anexo p.5):** clasificador de régimen de volatilidad D1, su prueba de truncado y la justificación con Train de sus parámetros (FEAT-018 emite `UNCLASSIFIED`).
- **IMPL-4:** estados reales del Risk Manager para el control previo a la Fase 3 (FEAT-020/022).
- **IMPL-5:** cableado de producción del `EvidenceProvider` (ET-10 en Paper/Live); ejecución de señales de salida.
- **Antes de una segunda corrida LLM real:** O-D3-1 (HTTP 504 como timeout) y O-D3-2 (cota de re-serialización para exponentes/±Infinity).
- **Observado pendiente:** normalización E9 sobre una salida real de Sonnet con propuesta (O-G4-3; no bloqueante).

## Siguiente

Plan de IMPL-4 (SOW WP-7): registro de FEATs, plan y autorización de inicio. Sin Paper, Live ni push.
