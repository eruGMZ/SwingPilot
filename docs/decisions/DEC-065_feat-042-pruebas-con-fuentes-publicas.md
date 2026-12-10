# DEC-065 — FEAT-042: enmienda de AC-042-1, pruebas con fuentes públicas y sesión operadora

**Fecha:** 2026-12-09
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** respuestas del propietario en sesión (2026-12-09), ambas la recomendación; dictamen y QA de solo lectura de «Opus decision manager production»; decisiones técnicas del Lead.
**Línea base:** `586e3f9`; DEC-051, DEC-052, DEC-055, DEC-064. **No modifica el contrato.**

## Contexto

AC-042-1 pedía re-ejecutar siete archivos de prueba con fuentes públicas reales sin cambiar aserciones. No es ejecutable: sus aserciones dependen de un precio guionizado (55000) y de un reloj fijo (DEC-051 §1 reconoció el mismo límite para AC-036-3).

## Decisión

**Del propietario**
1. **AC-042-1 se enmienda.** Las pruebas originales no se modifican y siguen SINTÉTICO. Se añaden pruebas paralelas opt-in (`tests/integration/test_feat042_public_sources.py`) con precio, USDT/MXN, filtros y reloj reales: equity (TC-RM-01), solo el cálculo del drawdown (TC-RM-08, no el bloqueo del 5 %) y una entrada con colocación del stop.
2. **Sesión operadora en B:** la suite, los registros y los commits los ejecuta una sesión dedicada («operadora production»), según DEC-060/061.

**Técnicas del Lead**
3. Las cinco pruebas nuevas son **SINTÉTICO**: AC-042-2 clasifica así el Telegram simulado. `tc_rm_01_flat` también, aunque no lo ejerce: la propuesta es construida y, sin posición, solo interviene el FX real. El revisor recomendó COMPLETO ante contrato silente; se adopta la lectura más estricta.
4. Opt-in con `RUN_BINANCE_PUBLIC_LIVE=1` (convención existente). Activarla en una corrida de la carpeta completa añade unos 3 minutos y 200 GET, y habilita también `test_binance_public_live.py`.

5. La primera suite completa detectó que el archivo nuevo incumplía `test_tests_use_only_fake_transport`. Se corrigió el archivo (transporte construido con la fábrica `build_transport_from_file` contra el servidor local, como en FEAT-038); la prueba de seguridad no se modificó.

## Queda solo SINTÉTICO, sin evidencia con fuente real

TC-RM-10; el bloqueo del 5 % (TC-RM-08); el disparo de stops (TC-STOP-001..012, incluido TC-STOP-010); `test_execution_recovery`; los ciclos de `test_feat036_paper_cycle` y `test_feat028_cycle`; `test_feat036_real_account` conserva «COMPLETO (frontera Paper)» según DEC-051.

## Alternativas descartadas

Solo re-clasificar (sin evidencia con reloj real en la ruta de órdenes); grabar y reproducir respuestas (sigue siendo sustitución).

## Aplicación

`tests/integration/test_feat042_public_sources.py`, `feature_list.json` v1.56.0, `harness/verification/IMPL-4_TC-RM_matrix.md`, `harness/plans/WP-9a_plan.md`, `implementation/conflict_register.md` (CONF-015/016), `progress.md`, `session-handoff.md`.
