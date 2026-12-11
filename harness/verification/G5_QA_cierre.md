# G5 — Evaluación de cierre

**Fecha:** 2026-12-11. **Evaluador:** Opus decision manager (sesión de producción, solo lectura). **Dictamen: PASS CON OBSERVACIONES**, sin GAP-CODE bloqueante.
**Alcance:** DEC-072 (infraestructura de Paper; v1 sin Live).

## Criterio
`harness/gates/gate_status.json` G5; `SOW_v1_operativa.md` (integración, aceptación, regresión, E2E Paper); `test_plan.md` §9 y §10.

## Resultado
- Condiciones de entrada 1 a 4 de DEC-066: cumplidas (`G5_entrada_corrida.md`).
- Regresión y suite completa en Laptop B sobre el árbol final: **3065 passed, 12 skipped, 0 failed** (42:38). Log: `/home/erick-pc/.cache/swingpilot-g5/full-suite-20261210T223511.log`.
- Primera evaluación: FAIL por falta de evidencia de TC-AC-03/04/15 hasta ORDER_FILLED. Tras la prueba nueva, TC-AC-03 resultó NO CONFORME (cadena causal); corregido en FEAT-045 y re-verificado: TC-AC-03, 04 y 15 CONFORME.
- Clasificación de la prueba nueva: SINTÉTICO. Sustituye estrategia (ET-10 forzado a ELIGIBLE), cliente LLM, mercado, Telegram y reloj; asigna `decision_cycle.risk_states` a mano y llama `confirm_startup` directamente.
- La corrida de 6 h se hizo en `9973d69`, antes de FEAT-045, que solo cambia `causation_id`.

## Obligaciones latentes (no bloquean G5)
- `build_paper_runtime` no asigna `decision_cycle.risk_states` (falla cerrado): corregir al cablear el ciclo de decisión.
- `execution/protection.py` STOP_LOSS_MODIFICATION rechazado: `causation_id` nulo; corregir cuando `adjust_stop` tenga llamador.

## Observaciones
- `EventStore.get_chain().complete` considera solo mensajes y es falso tras ORDER_SUBMITTED (E12 es un registro §6). Antes de G6: reconstrucción de solo lectura entre ambos almacenes, con prueba.
- Eventos fuera de data_flow §5 cuelgan del TRADE_PROPOSAL (contrato silente).
- El registro §6 de la puerta queda sin causa si hay 0 o 2+ autorizaciones aprobadas.
- `risk-state-<mes>` tiene varias raíces; la prueba no verifica orden temporal; `model_id` se compara con la configuración (no es evidencia de un LLM real).
- No hay matriz consolidada TC-AC-01..16 / test_plan: elaborarla antes de G6.
- Las 5 aserciones con fuentes reales de FEAT-042 no se repitieron tras FEAT-043 (DEC-072 punto 2).
- El log de la suite de FEAT-044 no registra el hash de commit.
- Sin aviso de Telegram al abrirse la posición; Fiscal Ledger escribe al salir; ver también `G5_entrada_corrida.md`.
