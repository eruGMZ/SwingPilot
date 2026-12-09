# IMPL-5 — QA independiente de cierre y reevaluación de G4 (IMPL-1..5)

**Fecha:** 2026-12-09. **Revisor:** «Opus decision manager» (sesión independiente, solo lectura). **Base:** `d128b3d`, árbol limpio, sin push. **Evidencia:** suite del Lead 2785 passed, 5 skipped; el revisor ejecutó `tests/security` (95 passed). Sin dependencias nuevas.

**Veredicto:** CONFORME CON OBSERVACIONES; GAP-CODE ninguno; GAP-DOC-1 (decidido por el propietario, DEC-052). **G4 IMPL-1..5: PASS CON OBSERVACIONES.**

## 1. Conformidad por FEAT (frente a AC y DEC-045..051)

| FEAT | Veredicto | Base |
|---|---|---|
| 029 Exchange simulado | CONFORME CON OBS | `fills` con disparador contra UPDATE; SINTÉTICO frente a Binance |
| 030 Fuentes públicas | CONFORME | `EarlyCloseCandle` resuelto por DEC-049 y aplicado en `recovery._review_candles` |
| 031 Fiscal Ledger | CONFORME CON OBS | TC-FL-004 PASS técnico; validez fiscal bloqueada por REQ-G-P08 |
| 032 Entrada | CONFORME | consumo atómico con ENTRY_PENDING; revalidación; DEC-046; el escaneo estático es heurístico (residual declarado) |
| 033 Stops y cierre protector | CONFORME CON OBS | DEC-047; CONF-014 consistente; TC-STOP SINTÉTICO |
| 034 Salidas y resultado | CONFORME | DEC-048; `/exit` revalida en ambos pasos; confirmación en memoria |
| 035 Reconciliación | CONFORME CON OBS | G1–G3 cerrados; notas de DEC-050 verificadas en código |
| 036 Cableado | CONFORME CON OBS | `ProcessLock` antes de abrir almacenes; el runner no llama `confirm_startup`; fixture no seleccionable; `run_mode="PAPER"` |

## 2. Observaciones

- **OBS-1** `paper_runner.run_once`: si `reconcile("BEFORE_CYCLE")` falla, decisión y entrada seguían en la misma iteración (corrección pedida, ver DEC-052).
- **OBS-2** `confirm_startup` no comprueba el resultado de la reconciliación de arranque (corrección pedida).
- **OBS-3** `bot._lookup`: sin `authorization_id` caía a correlation_id (corrección pedida: falla cerrado).
- **OBS-4** `ProcessLock` es un flock consultivo de un solo host; revisar para Laptop B.
- **OBS-5** DEC-051 §9 (segundo RISK_APPROVED con la primera en AWAITING_AUTH): documentado; la verificación 7 / INV-003 sigue bloqueando la entrada.
- **OBS-6** etiqueta COMPLETO de TC-RM: renombrada a «COMPLETO (frontera Paper)».
- Housekeeping: FEAT-007 sigue DONE-PARTIAL (su parte de Fiscal Ledger la cierra FEAT-031; faltan permisos/IP de claves e G6); REQ-G-P08 (consulta al contador) sin dueño de fase: se asigna a G6/propietario.

## 3. Obligaciones heredadas

Cerradas: FEAT-023/024/025/026/028 (según el listado del revisor) y las internas de FEAT-029..035. Válidamente diferidas a IMPL-6 (Binance real/Live): activo de comisión, límites de client id, filtros, TRADING/MARKET_LOT_SIZE, estado de cancelación, persistencia de `_rejected` y visibilidad del exchange real, permisos e IP de claves, verificación de comisión posterior al fill, parciales en el ledger (antes de Live), reemplazo atómico CONF-014 para Live.

**GAP-DOC-1:** CLI real, transporte real de Telegram con intake, supervisión externa/Laptop B, origen de configuración del EvidenceProvider, medición de frecuencia de USDTMXN y corrida con fuentes públicas reales estaban rotulados «IMPL-6» (Live, fuera de v1). Resuelto con la opción A: paquete **WP-9a** previo a G5 (DEC-052).

## 4. Clasificación de pruebas

SINTÉTICO frente a Binance (FEAT-029..035) declarado con honestidad. A WP-9a/IMPL-6: TC-STOP-001..012 (003, 009, 010, 011), AC-034-*, AC-035-*, re-ejecución de TC-RM con precio/FX reales, 13 casos de FEAT-028, transporte real de Telegram (TC-FLOW-003, TC-AC-06) y el ciclo completo con una estrategia aprobada real (no existe: Q58=A).

## 5. CONF

CONF-012, CONF-013 y CONF-014 consistentes con el código; siguen OPEN a la espera del lote de CR (CONF-014 se reevalúa antes de Live).

## 6. Invariantes

Fail-closed, modo↔fuente, auditoría append-only, veredicto de un solo uso, Telegram nunca autoridad y token fuera de logs: OK (salvo OBS-1/OBS-2, en corrección). Sin endpoints privados de Binance, firmas, Telegram real, Live, dependencias nuevas ni push.

## 7. G4 IMPL-1..5: PASS CON OBSERVACIONES

Criterio de salida (ciclo completo sin capital real) cumplido en la suite (SINTÉTICO); FEAT-029..036 DONE con QA independiente; bloqueos heredados de IMPL-4 cerrados; GAP-DOC-1 resuelto por DEC-052. Pendiente: **G5** (E2E Paper con fuentes públicas y transporte reales, WP-9a), **G6** (auditoría de seguridad: llamadas LLM fallidas facturables, límite de gasto de Anthropic —manual—, token de Telegram con transporte real), **G7** (aprobación explícita del propietario; libera solo Paper, nunca Live; sin estrategia aprobada, libera infraestructura, no una estrategia validada).

**No cubierto por presupuesto:** lectura línea a línea de `engine.py`, `exits.py` y el módulo fiscal; reejecución de la suite completa.
