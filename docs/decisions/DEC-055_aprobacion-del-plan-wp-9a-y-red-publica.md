# DEC-055 — Aprobación del plan WP-9a y autorización de red pública de solo lectura

**Fecha:** 2026-12-09
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** aprobación explícita del propietario en sesión (2026-12-09): «I approve the WP-9a plan; proceed with FEAT-037».
**Línea base:** `aae0db0`; DEC-053, DEC-054. **No modifica el contrato.**

## Decisión

1. **Se aprueba `harness/plans/WP-9a_plan.md` rev. 2** (FEAT-037..042) e inicia la implementación, empezando por FEAT-037.
2. **AUTORIZA: RED-PÚBLICA-SOLO-LECTURA** (D1 de DEC-054) para FEAT-040, FEAT-041 y FEAT-042: precio, tipo de cambio USDT/MXN y filtros de Binance mediante endpoints públicos, sin credenciales. Cada corrida real se reporta con su evidencia. No se usa antes de que FEAT-040 esté implementada y revisada.
3. **Siguen prohibidos:** Binance privado, órdenes reales, Live, LLM real, bot real de Telegram (reservado a G7 bajo DEC específica), dependencias nuevas sin autorización y push.
4. FEAT-037..039 no usan red ni bot real.

## Alternativas descartadas

Aprobar con DEC por corrida de red.

## Aplicación

`feature_list.json` v1.46.0 (FEAT-037..042 PENDING), `harness/plans/WP-9a_plan.md` (APROBADO rev. 2; corrección del punto 3 de §2), `session-handoff.md`, `progress.md`.
