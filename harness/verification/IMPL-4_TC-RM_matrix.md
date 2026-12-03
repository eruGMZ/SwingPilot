# IMPL-4 — Matriz TC-RM-01..16 (REQ-G-030)

**Feature:** FEAT-025 (AC-025-3). **Autorización:** DEC-038. **Estado:** borrador de implementación; pendiente de QA independiente y aceptación por el Lead.

Cada caso corresponde a un criterio de REQ-G-030 (RISK_POLICY «¿Cuándo se considera bien implementada esta política?»).

Clasificación:

- **COMPLETO:** la prueba ejerce el comportamiento real del Risk Manager de IMPL-4 sin sustituir ninguna fuente.
- **SINTÉTICO:** la prueba usa el contrato de eventos sintéticos de `src/swingpilot/risk/synthetic.py` (ORDER_FILLED → ORDER_EXECUTION, POSITION_CLOSE con PnL neto tras comisiones y REALIZED_LOSS, actualización a mercado → EQUITY_UPDATE), con la misma forma que emitirá IMPL-5, o un doble de prueba de una interfaz cuya implementación real llega después. **Obligación registrada:** re-ejecutar en IMPL-5 con la fuente real (cuenta del libro de Paper y almacén de operaciones), sin cambiar la aserción.
- **PENDIENTE FEAT-0xx:** el criterio depende de estados, bloqueos o de la autorización, que implementa otra feature de IMPL-4. Lo que ya cubre FEAT-023/025 se indica en la columna de evidencia.

Las pruebas están en `tests/unit/test_risk_manager.py` (RM), `tests/unit/test_risk_audit.py` (AU) y `tests/unit/test_risk_states.py` (ST, FEAT-024).

| Caso | Criterio de REQ-G-030 | Pruebas | Clasificación |
|---|---|---|---|
| TC-RM-01 | (1) El equity se calcula a partir de los saldos y posiciones reales | AU `test_synthetic_fill_equity_from_balances_and_positions`; RM `test_equity_cash_plus_market_value_usdt_and_mxn`. Saldos reales de Paper = libro de Paper (DEC-038 Q48), que llega en IMPL-5 | SINTÉTICO |
| TC-RM-02 | (2) El presupuesto del 1.5 % se actualiza con el equity actual | RM `test_budget_follows_current_equity`, `test_tc_ps_001_standard_formula` | COMPLETO |
| TC-RM-03 | (3) El sizing incorpora precio, costes y reserva de slippage | RM `test_tc_ps_001_standard_formula`, `test_tc_param_004_fee_floor_applied` | COMPLETO |
| TC-RM-04 | (4) El redondeo no permite exceder el presupuesto | RM `test_tc_ps_002_*`, `test_tc_ps_003_*`, `test_tc_ps_005_*`, `test_tc_ps_006_*`, `test_tc_ps_insufficient_balance_*` | COMPLETO |
| TC-RM-05 | (5) No pueden existir dos posiciones abiertas | RM `test_each_check_rejects_with_its_reason` (verificación 7, doble de `OperationStore`), `test_provisional_interfaces_fail_closed_never_approve`. Almacén real: FEAT-026; orden pendiente como posición (TC-INV-003-B): IMPL-5 | SINTÉTICO |
| TC-RM-06 | (6) Rechazo sin mecanismo de salida | RM `test_each_check_rejects_with_its_reason` (verificación 12), `test_first_failing_check_wins` | COMPLETO |
| TC-RM-07 | (7) Rechazo de cualquier promediado a la baja | RM verificación 7 (posición abierta) y 13 (duplicidad) con dobles de `OperationStore`. Almacén real: FEAT-026 | SINTÉTICO |
| TC-RM-08 | (8) El drawdown incorpora pérdidas realizadas y no realizadas | AU `test_synthetic_drawdown_includes_realized_and_unrealized` | SINTÉTICO |
| TC-RM-09 | (9) El bloqueo mensual se activa al alcanzar el 5 % | ST `test_baseline_frozen_within_month_and_new_month_freezes_new` (activación exacta al 5 % sobre referencia congelada; el cambio de mes no libera), `test_drawdown_lock_rejected_by_check_11_with_inv_002`, `test_drawdown_lock_triggers_pending_entry_hook`; RM `test_drawdown_exactly_5_percent_blocks`. El equity de entrada lo producirá la cuenta de Paper (IMPL-5) | SINTÉTICO |
| TC-RM-10 | (10) Tres pérdidas consecutivas activan la suspensión | ST `test_loss_streak_three_losses_zero_neutral_win_resets` (LOSS_STREAK_LOCK real; cero neutro; ganancia reinicia); AU `test_synthetic_close_net_pnl_and_realized_loss_streak`. El PnL neto de cierre lo producirá IMPL-5 | SINTÉTICO |
| TC-RM-11 | (11) Los bloqueos requieren las autorizaciones correspondientes para liberarse | ST `test_loss_streak_release_requires_four_steps_in_order` (4 pasos en orden; el tiempo no libera), `test_causes_coexist_and_release_is_selective`, `test_baseline_frozen_within_month_and_new_month_freezes_new` (drawdown solo por autorización humana), `test_tc_param_005_monthly_limit_auto_release_on_month_change` (DEC-010 Q28), `test_tc_rec_009_safe_mode_until_owner_confirms`, `test_exchange_desync_needs_reconciliation_and_owner`, `test_safe_mode_exit_and_loss_streak_steps_audited`. Pendiente: la verificación de identidad del propietario (`owner_id`) llega con FEAT-026/027; hoy solo se exige y se audita | COMPLETO |
| TC-RM-12 | (12) Los stops no pueden modificarse para ampliar el riesgo inicial | ST `test_protection_available_in_every_state_and_stop_never_widens` (INV-009 contra el stop inicial; STOP_LOSS_MODIFICATION auditado, aceptado o rechazado). El stop inicial y la solicitud de ajuste los producirán FEAT-026 (operación autorizada) e IMPL-5 (posición ejecutada); obligación de re-ejecución en IMPL-5 | SINTÉTICO |
| TC-RM-13 | (13) Se respeta el límite mensual de ocho operaciones | ST `test_tc_param_005_monthly_limit_auto_release_on_month_change`, `test_real_state_feeds_checks_8_9_11` (verificación 9 con el `MonthlyState` real); RM `test_each_check_rejects_with_its_reason`. Las operaciones completadas las producirá IMPL-5 | SINTÉTICO |
| TC-RM-14 | (14) Los agentes no ejecutan operaciones sin aprobación humana | RM `test_approved_conforms_to_4_2` (`requires_human_approval: true`; el Risk Manager no ejecuta). Puerta de ejecución: FEAT-026 | PENDIENTE FEAT-026 |
| TC-RM-15 | (15) Los errores de datos o sincronización producen comportamiento restrictivo | RM `test_no_provider_*`, `test_provider_error_*`, `test_stale_account_*`, `test_tc_param_002_*`, `test_unverifiable_*`, `test_malformed_proposal_*`, `test_any_exception_*`, `test_audit_failure_never_approves` | COMPLETO |
| TC-RM-16 | (16) Todos los eventos de riesgo quedan registrados y son auditables | AU `test_approved_decision_emits_full_section6_events`, `test_rejection_and_fail_closed_decisions_recorded`, `test_balance_reduction_is_audited`, `test_tc_sec_004_*`, `test_decision_reconstructed_from_records_only` | COMPLETO |

## Notas

- TC-RM-09/10/13 (FEAT-024): la lógica de estados es real (`RiskStateMachine`, SQLite durable); se clasifican SINTÉTICO porque sus entradas (equity a mercado, PnL neto de cierre, operaciones completadas) solo las produce la ejecución de IMPL-5. Obligación de re-ejecución en IMPL-5 con la cuenta y el almacén reales.
- Tipos de evento de §6 que IMPL-4 emite hoy desde el Risk Manager: EQUITY_UPDATE, RISK_BUDGET_CALCULATION, POSITION_SIZING, DRAWDOWN_UPDATE, TRADE_VALIDATION y TRADE_REJECTION; desde `RiskStateMachine` (FEAT-024): LOCK_ACTIVATED, LOCK_RELEASED, STOP_LOSS_MODIFICATION, DRAWDOWN_UPDATE y EQUITY_UPDATE (referencia mensual y conversión inicial de Paper). Desde el contrato sintético: ORDER_EXECUTION, POSITION_CLOSE, REALIZED_LOSS y EQUITY_UPDATE. HUMAN_AUTHORIZATION (FEAT-026) y BINANCE_SYNC_ERROR (IMPL-5 / Live) los admite el almacén, pero aún no los produce ningún componente.
