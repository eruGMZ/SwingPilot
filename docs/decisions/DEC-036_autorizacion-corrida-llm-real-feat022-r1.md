# DEC-036 — Autorización de la corrida LLM real FEAT022-R1 (AC-022-6)

**Fecha:** 2026-12-03
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** respuesta del propietario en sesión (2026-12-03): «Authorize run FEAT022-R1».
**Línea base:** contrato v1.14; DEC-017 Q47; DEC-035 §2 y anexo. **No modifica el contrato.**

## Autorización

Una (1) corrida real del ciclo E1..E9 de FEAT-022 con LLM, mediante `harness/verification/FEAT-022_corrida_real.py --run-ref FEAT022-R1 --real`, controlada por el libro de AC-022-6:

- Velas de SNAP-0001 **solo Train** (`open_time < 2024-03-15T00:00Z`); estrategia `TF_H4_A`; 100 velas por temporalidad; modo RESEARCH.
- Modelos y effort sin cambios (AC-022-7); tope de salida de 8000 tokens solo en esta ruta (DEC-035 anexo p.1).
- Peor caso reservado ≈ USD 0.399; bloqueo acumulado USD 0.50; tope mensual USD 5.
- **Condición previa:** QA independiente CONFORME de la corrección F5 del libro.
- Resultados en `tests/integration/results/FEAT-022_real_<utc>.json`.

AUTORIZA: CORRIDA-LLM FEAT022-R1

## No autoriza

Corridas adicionales, liberación de reservas (`LIBERAR-RESERVA` requiere otra decisión), Validation/OOS/LOCKBOX, cambios de modelos o effort, Paper, Live, push.
