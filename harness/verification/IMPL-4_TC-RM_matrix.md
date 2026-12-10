# IMPL-4 — Matriz TC-RM-01..16 (REQ-G-030)

**Feature:** FEAT-025 (AC-025-3). **Autorización:** DEC-038. **Estado:** revisada en la QA de cierre de IMPL-4 (2026-12-08, `IMPL-4_QA_cierre.md`): clasificación conforme; TC-RM-14 es COMPLETO en la frontera de la puerta tras cerrar GAP-CODE-1.

Cada caso corresponde a un criterio de REQ-G-030 (RISK_POLICY «¿Cuándo se considera bien implementada esta política?»).

Clasificación:

- **COMPLETO:** la prueba ejerce el comportamiento real del Risk Manager de IMPL-4 sin sustituir ninguna fuente.
- **SINTÉTICO:** la prueba usa el contrato de eventos sintéticos de `src/swingpilot/risk/synthetic.py` (ORDER_FILLED → ORDER_EXECUTION, POSITION_CLOSE con PnL neto tras comisiones y REALIZED_LOSS, actualización a mercado → EQUITY_UPDATE), con la misma forma que emitirá IMPL-5, o un doble de prueba de una interfaz cuya implementación real llega después. **Obligación registrada:** re-ejecutar en IMPL-5 con la fuente real (cuenta del libro de Paper y almacén de operaciones), sin cambiar la aserción.
- **PENDIENTE FEAT-0xx:** el criterio depende de estados, bloqueos o de la autorización, que implementa otra feature de IMPL-4. Lo que ya cubre FEAT-023/025 se indica en la columna de evidencia.

Las pruebas están en `tests/unit/test_risk_manager.py` (RM), `tests/unit/test_risk_audit.py` (AU) `tests/unit/test_risk_states.py` (ST, FEAT-024), `tests/unit/test_operations.py` (OP, FEAT-026) y `tests/security/test_execution_gate.py` (GT, FEAT-026).

| Caso | Criterio de REQ-G-030 | Pruebas | Clasificación |
|---|---|---|---|
| TC-RM-01 | (1) El equity se calcula a partir de los saldos y posiciones reales | AU `test_synthetic_fill_equity_from_balances_and_positions`; RM `test_equity_cash_plus_market_value_usdt_and_mxn`. Saldos reales de Paper = libro de Paper (DEC-038 Q48), que llega en IMPL-5 | SINTÉTICO |
| TC-RM-02 | (2) El presupuesto del 1.5 % se actualiza con el equity actual | RM `test_budget_follows_current_equity`, `test_tc_ps_001_standard_formula` | COMPLETO |
| TC-RM-03 | (3) El sizing incorpora precio, costes y reserva de slippage | RM `test_tc_ps_001_standard_formula`, `test_tc_param_004_fee_floor_applied` | COMPLETO |
| TC-RM-04 | (4) El redondeo no permite exceder el presupuesto | RM `test_tc_ps_002_*`, `test_tc_ps_003_*`, `test_tc_ps_005_*`, `test_tc_ps_006_*`, `test_tc_ps_insufficient_balance_*` | COMPLETO |
| TC-RM-05 | (5) No pueden existir dos posiciones abiertas | OP `test_tc_ops_state_003_single_active_operation` (verificación 7 con el `OperationStore` real: una operación AUTHORIZED bloquea la segunda, INV-003), `test_position_divergence_activates_manual_review`; RM `test_each_check_rejects_with_its_reason`, `test_provisional_interfaces_fail_closed_never_approve`. Los estados con posición (ENTRY_FILLED, POSITION_OPEN, EXIT_PENDING) y la orden pendiente como posición (TC-INV-003-B) los producirá IMPL-5; obligación de re-ejecución en IMPL-5 | SINTÉTICO |
| TC-RM-06 | (6) Rechazo sin mecanismo de salida | RM `test_each_check_rejects_with_its_reason` (verificación 12), `test_first_failing_check_wins` | COMPLETO |
| TC-RM-07 | (7) Rechazo de cualquier promediado a la baja | OP `test_tc_ops_state_003_single_active_operation` (verificación 7) y `test_check_13_duplicate_with_real_store` (verificación 13) con el `OperationStore` real; RM verificaciones 7 y 13. La posición abierta real la producirá IMPL-5; obligación de re-ejecución en IMPL-5 | SINTÉTICO |
| TC-RM-08 | (8) El drawdown incorpora pérdidas realizadas y no realizadas | AU `test_synthetic_drawdown_includes_realized_and_unrealized` | SINTÉTICO |
| TC-RM-09 | (9) El bloqueo mensual se activa al alcanzar el 5 % | ST `test_baseline_frozen_within_month_and_new_month_freezes_new` (activación exacta al 5 % sobre referencia congelada; el cambio de mes no libera), `test_drawdown_lock_rejected_by_check_11_with_inv_002`, `test_drawdown_lock_triggers_pending_entry_hook`; RM `test_drawdown_exactly_5_percent_blocks`. El equity de entrada lo producirá la cuenta de Paper (IMPL-5) | SINTÉTICO |
| TC-RM-10 | (10) Tres pérdidas consecutivas activan la suspensión | ST `test_loss_streak_three_losses_zero_neutral_win_resets` (LOSS_STREAK_LOCK real; cero neutro; ganancia reinicia); AU `test_synthetic_close_net_pnl_and_realized_loss_streak`. El PnL neto de cierre lo producirá IMPL-5 | SINTÉTICO |
| TC-RM-11 | (11) Los bloqueos requieren las autorizaciones correspondientes para liberarse | ST `test_loss_streak_release_requires_four_steps_in_order` (4 pasos en orden; el tiempo no libera), `test_causes_coexist_and_release_is_selective`, `test_baseline_frozen_within_month_and_new_month_freezes_new` (drawdown solo por autorización humana), `test_tc_param_005_monthly_limit_auto_release_on_month_change` (DEC-010 Q28), `test_tc_rec_009_safe_mode_until_owner_confirms`, `test_exchange_desync_needs_reconciliation_and_owner`, `test_safe_mode_exit_and_loss_streak_steps_audited`. Pendiente: la verificación de identidad del propietario (`owner_id`) llega con FEAT-026/027; hoy solo se exige y se audita | COMPLETO |
| TC-RM-12 | (12) Los stops no pueden modificarse para ampliar el riesgo inicial | ST `test_protection_available_in_every_state_and_stop_never_widens` (INV-009 contra el stop inicial; STOP_LOSS_MODIFICATION auditado, aceptado o rechazado). El stop inicial y la solicitud de ajuste los producirán FEAT-026 (operación autorizada) e IMPL-5 (posición ejecutada); obligación de re-ejecución en IMPL-5 | SINTÉTICO |
| TC-RM-13 | (13) Se respeta el límite mensual de ocho operaciones | ST `test_tc_param_005_monthly_limit_auto_release_on_month_change`, `test_real_state_feeds_checks_8_9_11` (verificación 9 con el `MonthlyState` real); RM `test_each_check_rejects_with_its_reason`. Las operaciones completadas las producirá IMPL-5 | SINTÉTICO |
| TC-RM-14 | (14) Los agentes no ejecutan operaciones sin aprobación humana | GT `test_tc_rm_14_no_verdict_without_human_approval`, `test_tc_ac_09_a_*` … `test_tc_ac_09_d_*`, `test_static_only_execution_gate_builds_verdict`, `test_static_scan_detects_planted_forgery`, `test_direct_construction_rejected`, `test_forgery_*` (replace, subclase, object.__new__/__setattr__, mutación, pickle/copy), `test_verdict_single_use`; veredicto con digest persistido, validado y consumido una sola vez por `verify_verdict` (QA G1); OP `test_wrong_owner_rejected_audited_no_effect`. Demostrado en la frontera de la puerta (DEC-038 Q53); la regresión contra el Execution Engine real es obligación de IMPL-5 | COMPLETO |
| TC-RM-15 | (15) Los errores de datos o sincronización producen comportamiento restrictivo | RM `test_no_provider_*`, `test_provider_error_*`, `test_stale_account_*`, `test_tc_param_002_*`, `test_unverifiable_*`, `test_malformed_proposal_*`, `test_any_exception_*`, `test_audit_failure_never_approves` | COMPLETO |
| TC-RM-16 | (16) Todos los eventos de riesgo quedan registrados y son auditables | AU `test_approved_decision_emits_full_section6_events`, `test_rejection_and_fail_closed_decisions_recorded`, `test_balance_reduction_is_audited`, `test_tc_sec_004_*`, `test_decision_reconstructed_from_records_only` | COMPLETO |

## Notas

- TC-RM-09/10/13 (FEAT-024): la lógica de estados es real (`RiskStateMachine`, SQLite durable); se clasifican SINTÉTICO porque sus entradas (equity a mercado, PnL neto de cierre, operaciones completadas) solo las produce la ejecución de IMPL-5. Obligación de re-ejecución en IMPL-5 con la cuenta y el almacén reales.
- Tipos de evento de §6 que IMPL-4 emite hoy desde el Risk Manager: EQUITY_UPDATE, RISK_BUDGET_CALCULATION, POSITION_SIZING, DRAWDOWN_UPDATE, TRADE_VALIDATION y TRADE_REJECTION; desde `RiskStateMachine` (FEAT-024): LOCK_ACTIVATED, LOCK_RELEASED, STOP_LOSS_MODIFICATION, DRAWDOWN_UPDATE y EQUITY_UPDATE (referencia mensual y conversión inicial de Paper). Desde el contrato sintético: ORDER_EXECUTION, POSITION_CLOSE, REALIZED_LOSS y EQUITY_UPDATE. Desde el backend de autorización y la puerta (FEAT-026): HUMAN_AUTHORIZATION y TRADE_VALIDATION (etapa EXECUTION_GATE), con operation_id real. BINANCE_SYNC_ERROR (IMPL-5 / Live) lo admite el almacén, pero aún no lo produce ningún componente.
- Mensajes §2 del backend (FEAT-026, QA D5): OPERATION_STATE_CHANGED y AUTHORIZATION_INVALIDATED con `source` `execution_engine`, UNAUTHORIZED_APPROVAL_ATTEMPT con `telegram_bot` y AUTHORIZATION_EXPIRED con `authorization_backend`, según el catálogo. **Desviación registrada:** la revocación del propietario, la invalidación por la puerta y la invalidación por INV-003 (DEC-040 D3) usan AUTHORIZATION_INVALIDATED, que §2 describe solo para el reinicio (REQ-G-032).

## Re-ejecución en IMPL-5 (FEAT-036, AC-036-3, DEC-051)

Pruebas: `tests/integration/test_feat036_real_account.py` (`test_tc_rm_NN_real_*`). Reales: exchange simulado, `PaperAccountProvider`, `RiskManager`, motores de entrada/protección/salida, `OperationStore`, `RiskStateMachine`, Fiscal Ledger, rutas reales `/approve` y `/exit`. «COMPLETO (frontera Paper)» = cuenta y motor Paper no sustituidos; SINTÉTICO frente a Binance y a las fuentes públicas. Dobles (entradas, no el objeto del criterio): precio público y FX (55000/20), reloj, transporte de Telegram y Risk Analyst. Las pruebas originales se conservan sin cambios; el mapeo original → nuevo es 1 a 1 por caso.

| Caso | Clasificación tras IMPL-5 | Nota |
|---|---|---|
| TC-RM-01 | COMPLETO (frontera Paper) | equity de saldos y posición reales |
| TC-RM-05 | COMPLETO (frontera Paper) | POSITION_OPEN real; segunda propuesta rechazada (verificación 7, INV-003) |
| TC-RM-07 | COMPLETO (frontera Paper) | verificación 7 / INV-003 para promediado y duplicada |
| TC-RM-08 | COMPLETO (frontera Paper) | drawdown con pérdida realizada y no realizada |
| TC-RM-09 | COMPLETO (frontera Paper) | activación real; con la posición cerrada la propuesta se rechaza (verificación 8, INV-002) |
| TC-RM-10 | COMPLETO (frontera Paper) | tres cierres reales con pérdida; LOSS_STREAK_LOCK |
| TC-RM-12 | COMPLETO (frontera Paper) | por `ProtectionEngine.adjust_stop`; ampliar no cambia la orden del exchange; «igual» se rechaza (B.6: `requested_stop > current_stop`) |
| TC-RM-13 | COMPLETO (frontera Paper) | ocho cierres reales; novena rechazada (verificación 9 / INV-010) |

Casos de FEAT-028: 33 re-ejecutados sin cambiar aserciones con un `PaperAccountProvider` real (envoltorio `test_feat028_case_with_real_paper_account`); 13 permanecen SINTÉTICO por no usar cuenta PAPER_LEDGER o no construir el proveedor; 2 parametrizados excluidos (sin cuenta). LLM, mercado, reloj y Telegram son dobles; el ciclo completo de extremo a extremo (AC-036-4) es SINTÉTICO (estrategia fixture, ET-10 parcheado).

## WP-9a: fuentes públicas reales (FEAT-042, DEC-065)

Pruebas opt-in en `tests/integration/test_feat042_public_sources.py`. Son adicionales: no cambian la clasificación de las filas anteriores. Todas son **SINTÉTICO** (Telegram local y análisis fijo). Reales: precio, USDT/MXN, filtros, reloj (salvo la prueba de datos vencidos), `PaperAccountProvider` y motores Paper.

| Caso | Prueba | Alcance cubierto | No cubierto con fuente real |
|---|---|---|---|
| TC-RM-01 | `test_tc_rm_01_flat_*`, `test_tc_rm_01_open_position_*` | equity sin y con posición | — |
| TC-RM-08 | `test_tc_rm_08_drawdown_calculation_*` | cálculo del drawdown realizado y no realizado | activación del bloqueo del 5 % |
| TC-RM-10 | — | — | todo el caso |
| Entrada | `test_entry_relative_to_observed_price_*` | slippage de Q59 y colocación del stop | disparo del stop |
| Datos vencidos | `test_stale_real_data_blocks_without_default` | bloqueo sin valor por defecto | — |
