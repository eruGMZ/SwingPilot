# QA independiente consolidada de cierre de IMPL-3 — FEAT-017..022

**Fecha:** 2026-12-03 · **Autoridad:** DEC-035 paso 2 · **Revisor:** sesión «QA independiente» (Opus), solo lectura salvo este informe.
**Base revisada:** HEAD `73975cf` (el encargo citaba `8abe699`; `73975cf` solo añade DEC-035 y la conciliación documental de `feature_list.json`; `git diff --stat 8abe699 HEAD` no toca código ni pruebas).
**Criterios:** `feature_list.json` FEAT-017..022 `acceptance_criteria` (contrato v1.14; CR-023/024/025), definitivos por DEC-035 §3.1. **Excluido:** AC-022-6 (en implementación; QA propia).
**Método:** cada AC contrastado con el código (no solo con nombres de prueba) y con las pruebas que lo ejercitan. `closure_reconciliation` tratado como afirmación por verificar.

## 0. Ejecución

- **Pruebas:** `pytest tests/unit tests/security` sobre una copia limpia de HEAD (`git archive 73975cf`, en el scratchpad de la sesión), no sobre el árbol de trabajo: durante la QA el árbol tenía cambios ajenos en curso (`src/swingpilot/ai/{budget,orchestrator,provider}.py`, AC-022-6). Resultado: **1940 passed, 0 failed, 0 skipped; código 0; 516 s**.
- **Alcance temporal:** al terminar esta QA el árbol de trabajo modificaba además `src/swingpilot/engines/cycle.py` y añadía `src/swingpilot/ai/ledger.py` (AC-022-6). Los dictámenes de FEAT-022 (AC-022-1..5, -7) y de AC-021-* que pasan por el ciclo valen para HEAD `73975cf`; deben revalidarse con la suite completa tras integrar AC-022-6.
- **Validadores** (`scripts/`): `validate_gates.py`, `validate_manifest.py`, `validate_requirements.py` → código 0, «OK» los tres.
- Sin commit, sin push, sin gasto de IA, sin acceso al registro ni a datos reales fuera de lectura.

## 1. Dictamen por FEAT

| FEAT | Dictamen | Motivo |
|---|---|---|
| FEAT-017 | **CONFORME CON OBSERVACIONES** | 16/16 AC MET. Observaciones solo documentales (estados de CR-023/024/025 obsoletos). |
| FEAT-018 | **CONFORME CON OBSERVACIONES** | AC-018-1, -3, -5 MET; AC-018-2 MET (rama UNCLASSIFIED) + DEFERRED-OK (clasificador y parámetros); AC-018-4 MET (determinismo, sin LLM) + DEFERRED-OK (truncado); AC-018-6 DEFERRED-OK. |
| FEAT-019 | **CONFORME CON OBSERVACIONES** | 6/6 MET. El conflicto de AC-019-4 es un registro obsoleto. |
| FEAT-020 | **CONFORME CON OBSERVACIONES** | 9/9 MET. El cableado de producción del `EvidenceProvider` es de IMPL-5 y falta declararlo. |
| FEAT-021 | **CONFORME CON OBSERVACIONES** | 5/5 MET. QA3E-01 resuelto en sustancia; una brecha de prueba menor (GAP-TEST). |
| FEAT-022 | **CONFORME CON OBSERVACIONES** (sin AC-022-6) | AC-022-1..5 y -7 MET; observación sobre el hash de la snapshot (AC-022-4). |

Ningún NO CONFORME. Ninguna GAP-CODE.

## 2. Matriz por criterio

Rutas de prueba relativas a `tests/`. «MET» = el código implementa la redacción vigente y las pruebas citadas la ejercitan y pasan en HEAD.

### FEAT-017

| AC | Dictamen | Evidencia |
|---|---|---|
| AC-017-1 | MET | `unit/test_research.py::test_twelve_states_and_forward_only`, `::test_req_g_107_ai_cannot_approve_or_open_oos`, `::test_qa3r2_04b_*`; ET-8: `unit/test_cr024_b8_2_approval_transition.py` (9 pruebas, incl. `::test_genuine_et8_eligible_and_approval_persisted_under_lock`, `::test_bypass_paths_denied`); `approval_binding`: `unit/test_cr025_i1_approval_binding.py::test_genuine_approval_persists_exact_binding_derived_from_evidence`, `::test_caller_supplied_binding_rejected_and_nothing_written` (TC-ML-030). Código: esquema cerrado en `src/swingpilot/research/experiments.py:209-219`. |
| AC-017-2 | MET | `unit/test_research.py::test_tc_ml_010_rejected_experiments_are_kept_and_counted`; registro real: EXP-0002 REJECTED conservado con sus resultados (`research/experiments/registry.jsonl`, línea final; DEC-034). |
| AC-017-3 | MET | `unit/test_research.py::test_freeze_rejects_incomplete_or_invalid`, `::test_freeze_hash_is_canonical`, `::test_tc_ml_013_deviation_after_oos_derived_from_access_log`; `unit/test_cr020_regressions.py` (TC-ML-022); `unit/test_cr023_b3_preregistration.py` (almacén y ET-1); `unit/test_prereg_store.py` (24 pruebas: sin sobrescritura, enlaces simbólicos, Fail-Closed). Conteo de huecos: congelado en `snapshot.exclusion_policy.counts` (ligado por CR-026). |
| AC-017-4 | MET | `unit/test_research.py::test_tc_ml_014_min_history_formula_and_limitation`, `::test_tc_ml_014_insufficient_history_stays_in_design`; piloto: `unit/test_cr023_b3_preregistration.py::test_pilot_exemption_only_with_pilot_class_and_class_is_required`, `::test_pilot_loader_delivers_train_only_and_confirmatory_keeps_train_val`, `::test_pilot_cannot_enter_oos_evaluation_but_confirmatory_can`, `::test_b3_01_pilot_cannot_reach_oos_evaluation_through_a_direct_transition`. |
| AC-017-5 | MET (DEC-035 §3.2: mecanismo acreditado con pruebas) | `unit/test_research.py::test_tc_ml_011_wf_structure_and_embargo`. Sin corrida real de WF: correcto por DEC-035 §3.2. |
| AC-017-6 | MET | `unit/test_research.py::test_tc_ml_018_a_*`, `::test_tc_ml_018_b_*`, `::test_tc_ml_018_c_*`, `::test_tc_ml_018_d_*`, `::test_execution_model_floors_and_summary_separates_gross_costs_net`, `::test_qa3r2_06_*`. |
| AC-017-7 | MET | `unit/test_research.py::test_tc_ml_002_truncation_invariance`, `::test_tc_ml_003_scaler_fits_only_on_train_data_once`, `::test_qa3_11_strategy_only_sees_past_and_future_perturbation_is_irrelevant`; `unit/test_feat020_tf_h4.py::test_truncation_no_look_ahead`. Confirmado además sobre datos reales en la QA de WP-2 (truncado en 3 cortes, trades idénticos). |
| AC-017-8 | MET | `unit/test_research.py::test_tc_ml_004_*`, `::test_tc_ml_005_*`, `::test_tc_ml_006_*`, `::test_qa3_05_*`, `::test_qa3r2_01_*`; `unit/test_trials_accounting.py`, `unit/test_cr020_regressions.py`, `unit/test_qa_cr020_0{1,2}.py` (TC-ML-020..024); `unit/test_cr023_b7_acceptance_window.py`; resultado canónico y TECHNICAL: `unit/test_cr024_i1_result_serialization.py::test_issue_window_result_serialization_failure_is_technical`. |
| AC-017-9 | MET | `unit/test_cr023_b6_consumption_credential.py::test_already_consumed_still_returns_none_then_record_raises`; `unit/test_cr023_b6_context_reading.py::test_read_failure_after_consumption_delivers_nothing_and_stays_consumed`; `unit/test_cr023_b7_e2e_window.py::test_oos_to_lockbox_gating_loader_not_called_after_unfavorable_oos`; `unit/test_cr024_i3_integration.py::test_second_consumption_of_same_partition_in_another_snapshot_rejected`, `::test_lockbox_et4_blocked_when_oos_consumed_but_not_persisted`; `unit/test_cr024_i2c_persistence_e2e.py::test_fixd_*` (evaluación única, también entre procesos y tras reinicio). |
| AC-017-10 | MET | Condiciones cumplidas y verificables: D1 (DEC-022, procedencia en el registro), D3 (`d6830a3`), D4 (SNAP-0001 con `verify_snapshot` OK y manifiesto ligado en el preregistro de EXP-0002). Mecanismo: `unit/test_cr023_b3_preregistration.py::test_et1_snapshot_must_match_the_verified_development_manifest`. |
| AC-017-11 | MET | WP-2 (DEC-033): backtest de Train reproducible (`harness/verification/WP-2_EXP-0002_backtest_train.py --metrics-only`, reproducido byte a byte por esta QA), contabilizado (E = 4, N_pre = 12; `unit/test_research.py::test_repository_registry_contains_declared_antecedents`), con O3/O4 (`unit/test_cr023_b3_preregistration.py::test_o4_*`). Sin OOS ni LOCKBOX. |
| AC-017-12 | MET | `security/test_impl3_isolation.py::test_new_packages_have_no_private_endpoints_or_secrets`, `::test_new_packages_import_no_llm_or_credentials`. |
| AC-017-13 | MET | `unit/test_research.py::test_repository_registry_contains_declared_antecedents` (4 + 4 por clase de evidencia), `::test_qa3_03_antecedents_restricted_and_not_eligible`. |
| AC-017-14 | MET | `unit/test_cr023_b4_independence.py` (matriz ET/V, V1–V8, contaminación por intersección de periodos, `::test_d33_unaffected_experiment_with_disjoint_windows_stays_independent`, `::test_missing_evidence_is_never_not_applicable_and_unknown_stage_fails`, `::test_b62_lockbox_requires_consumed_oos_in_pre_and_post`); B5–B7. CR-024: `unit/test_cr024_i3_integration.py::test_v4pre_lockbox_denied_without_store_or_with_unfavorable_or_evidence_only`; ET-8: `unit/test_cr024_b8_1_approval_attestation.py::test_evaluation_hash_binding`. |
| AC-017-15 | MET | Tipos y lectura estricta: `unit/test_cr024_i1_result_serialization.py` (15 pruebas, incl. `::test_f64_tagging_and_signed_zero_nan_inf`, `::test_strict_reading_roundtrip_and_rejections`, `::test_evaluator_version_system_derived_nonempty`, `::test_issued_result_opaque_immutable_not_forgeable`); almacén: `unit/test_cr024_i2a_result_store.py`; marcador y estados: `unit/test_cr024_i2b_window_result_marker.py::test_reconciliation_states_and_no_automatic_recovery`, `::test_favorable_authoritative_predicate`; incertidumbre: `unit/test_cr024_i2c_persistence_e2e.py::test_failure_injection_*`; EVIDENCE_ONLY por CLI: `unit/test_cr024_i3_integration.py::test_normal_persistence_rejects_evidence_only_and_cli_recovers`, `::test_cli_recovery_*`. |
| AC-017-16 | MET | `unit/test_cr025_i2_v9_integrity.py` (14 pruebas): conjunto vacío en producción (`::test_production_historical_set_is_empty`), ligadura ausente = TECH, atestación alterada o duplicada, evidencia corrupta tras APPROVED (`::test_gap01_*`, `::test_gap02_*`), orden de eventos, directorio de decisiones aportado por el llamador (`::test_fixe_*`). ET-10: `unit/test_cr025_b9_{1..4}_*.py`. Código revisado frente a la redacción: `src/swingpilot/research/independence.py:499-551` (V9; todo fallo vía `_tech`), `:578-585` (excepción inesperada → TECH), `src/swingpilot/research/experiments.py:1201-1215` (nombre DEC-NNN…md, sin enlace simbólico). Las fixtures históricas usan `monkeypatch` por prueba (`unit/test_cr025_i2_v9_integrity.py:68`, `unit/test_cr024_b8_3_promotion_eligibility.py:72`). |

### FEAT-018

| AC | Dictamen | Evidencia |
|---|---|---|
| AC-018-1 | MET | `unit/test_engines.py::test_regime_without_spec_is_unclassified` (causation = E1), `::test_tc_msg_004_payloads_validate_and_missing_fields_are_rejected` (esquema B.2), `::test_feat_022_full_cycle_e1_to_e9_reconstructible` (correlation del ciclo). |
| AC-018-2 | MET (UNCLASSIFIED sin parámetros aprobados) + DEFERRED-OK (DEC-035 §1) | `unit/test_engines.py::test_regime_without_spec_is_unclassified`; `src/swingpilot/engines/regime.py:74-75`. **Observación O-18a:** en `src` no existe el clasificador de volatilidad D1 por percentiles; solo el protocolo `RegimeSpec` (`regime.py:25-35`), ejercitado con un doble de prueba. DEC-035 §1 difiere explícitamente la *justificación con Train de parámetros*; conviene que el propietario confirme que el recorte cubre también la implementación del clasificador (se infiere de «cierre con UNCLASSIFIED», pero no lo dice). |
| AC-018-3 | MET | `unit/test_engines.py::test_regime_spec_insufficient_persistence_and_determinism` (INSUFFICIENT_DATA + missing_data), `::test_regime_missing_last_d1_is_error`, `::test_qa3e_03_regime_inconsistent_candles_are_data_inconsistent` (ERROR con `regime_label = UNCLASSIFIED`). |
| AC-018-4 | MET (determinismo, sin LLM) + DEFERRED-OK (truncado) | `unit/test_engines.py::test_regime_spec_insufficient_persistence_and_determinism` (a == b), `security/test_impl3_isolation.py::test_new_packages_import_no_llm_or_credentials`. Sin especificación no hay mediciones: la prueba de truncado solo tiene objeto con el clasificador diferido (O-18a). |
| AC-018-5 | MET | `unit/test_engines.py::test_required_regime_not_met_is_not_eligible`; el piloto no declara régimen. |
| AC-018-6 | DEFERRED-OK | DEC-035 §1 (deuda de v1). |

### FEAT-019

| AC | Dictamen | Evidencia |
|---|---|---|
| AC-019-1 | MET | `unit/test_ml_registry.py::test_identity_and_hash_of_data_code_params`, `::test_qa3_18_hashes_must_be_sha256`. |
| AC-019-2 | MET | `unit/test_ml_registry.py::test_tc_ml_009_promotion_only_after_human_review_approved`; ET-9: `unit/test_cr024_b8_3_promotion_eligibility.py` (9 pruebas: genuino, bypass, pérdida técnica y metodológica, corrupción, concurrencia); V9 en ET-9: `unit/test_cr025_i2_v9_integrity.py::test_genuine_et9_with_v9_ok_promotes`, `::test_missing_binding_is_tech_and_blocks_promotion`, `::test_bypass_without_promotion_check_or_with_lambda_still_denied`. |
| AC-019-3 | MET | `unit/test_ml_registry.py::test_tc_ml_008_degradation_suspends_without_retraining`, `::test_psi_trigger`, `::test_psi_values`, `::test_qa3_14_non_finite_inputs_suspend`; `unit/test_engines.py::test_ml_active_suspended_and_missing_predictor`. |
| AC-019-4 | MET — ver (b) | `unit/test_engines.py::test_ml_no_active_model`, `::test_tc_msg_004_*` (esquema B.3, `src/swingpilot/engines/schemas.py:107`), `::test_tc_flow_010_ml_based_not_eligible_without_inference`. |
| AC-019-5 | MET | `unit/test_ml_registry.py::test_no_training_code_in_ml_package`; `security/test_impl3_isolation.py::test_no_strategy_definitions_in_impl3_packages`; modelos de juguete solo en `tests/` (`FakePredictor`). |
| AC-019-6 | MET | `security/test_impl3_isolation.py::test_new_packages_import_no_llm_or_credentials`; `unit/test_engines.py::test_tc_flow_007_binary_rule_no_confidence`, `::test_tc_ac_07_deterministic_part_is_reproducible`. |

### FEAT-020

| AC | Dictamen | Evidencia |
|---|---|---|
| AC-020-1 | MET | `unit/test_engines.py::test_engine_rejects_invalid_definitions` (APPROVED exige `experiment_ref`), `::test_qa3e_05_*`; `unit/test_feat020_tf_h4.py::test_config_schema`, `::test_config_tampering_rejected`. |
| AC-020-2 | MET — ver (a) | `unit/test_engines.py::test_tc_flow_009_*`; ET-10 genuino sin elusiones: `unit/test_cr025_b9_1_et10_matrix_schema.py`, `..._b9_2_et10_lock.py` (2 s, `time.monotonic()`, sin reintentos), `..._b9_3_et10_resolver.py`, `..._b9_4_et10_engine.py` (ERROR `ELIGIBILITY_UNDETERMINED`, `CONFIRMATORY_ELIGIBILITY_LOST`, salidas y stops conservados). Código: `src/swingpilot/engines/strategy.py:286-290`. |
| AC-020-3 | MET | `unit/test_engines.py::test_tc_msg_004_*` (sin `confidence`), `::test_qa3e_10_b4_candidate_rules_are_enforced`, `::test_tc_flow_004_005_*`. |
| AC-020-4 | MET | `unit/test_engines.py::test_tc_flow_001_no_candidate_zero_llm`, `::test_feat_022_no_setup_cycle_makes_zero_llm_calls`. |
| AC-020-5 | MET | `unit/test_engines.py::test_tc_flow_004_005_multiple_candidates_and_single` (dos candidatos idénticos → MULTIPLE_ENTRY_CANDIDATES). |
| AC-020-6 | MET (ejecución de la salida: IMPL-5, declarado) | `unit/test_engines.py::test_tc_flow_006_exit_has_priority_and_stop_request`, `::test_qa3e_02_*`. |
| AC-020-7 | MET (estados reales: IMPL-4, declarado) | `unit/test_engines.py::test_tc_ai_007_pre_phase3_block`. |
| AC-020-8 | MET | `security/test_impl3_isolation.py::test_tf_h4_pilot_is_research_only_and_never_approved`; `unit/test_feat020_tf_h4.py::test_research_excluded_in_paper_live`, `::test_research_included_in_research_mode`; uso real en WP-2. |
| AC-020-9 | MET | `security/test_impl3_isolation.py::test_new_packages_import_no_llm_or_credentials`; `unit/test_engines.py::test_tc_ac_07_*`. |

### FEAT-021

| AC | Dictamen | Evidencia |
|---|---|---|
| AC-021-1 | MET | `unit/test_engines.py::test_tc_norm_001_proposal_takes_operative_fields_from_candidate`, `::test_tc_norm_003_versions`; sin LLM: `security/test_impl3_isolation.py::test_new_packages_import_no_llm_or_credentials`. |
| AC-021-2 | MET + **GAP-TEST menor** | `unit/test_engines.py::test_tc_norm_002_inconsistent_synthesis_yields_no_proposal` (stop, strategy_id, entry_zone, take_profit), `::test_feat_022_inconsistent_synthesis_no_proposal` (registro en el EventStore). Falta el caso `strategy_version` distinto: el parametrizado (`tests/unit/test_engines.py:503-505`) no lo incluye, aunque el código lo comprueba (`src/swingpilot/engines/normalizer.py:138`). |
| AC-021-3 | MET | `unit/test_engines.py::test_tc_norm_004_proposal_out_of_contract_is_recorded`, `::test_cr019_rejection_schema_forbids_operative_fields_and_enforces_conditionals`. |
| AC-021-4 | MET | `unit/test_engines.py::test_tc_norm_001_*` (causation = E8, `source_candidate_message_id`), `_assert_rejection` (`synthesis_message_id`). |
| AC-021-5 | MET (consumo real: IMPL-4, declarado) | `unit/test_engines.py::test_feat_022_full_cycle_e1_to_e9_reconstructible` (sin eventos `RISK_`/`ORDER_`); `security/test_impl3_isolation.py::test_new_packages_have_no_private_endpoints_or_secrets`. El destino contractual es `risk_manager` (`normalizer.py:168`), que no existe en IMPL-3. |

### FEAT-022 (sin AC-022-6)

| AC | Dictamen | Evidencia |
|---|---|---|
| AC-022-1 | MET | `unit/test_engines.py::test_feat_022_full_cycle_e1_to_e9_reconstructible` (9 eventos encadenados, sin `RISK_`/`ORDER_`). |
| AC-022-2 | MET | Mismo test: velas simuladas y agentes con fixtures (`RoutingClient`), sin red ni costo. La rama «velas de la snapshot» no es exigida («o simuladas»). |
| AC-022-3 | MET | Los seis motivos de NO_SETUP: `unit/test_engines.py::test_tc_flow_001_*`, `::test_tc_flow_004_005_*`, `::test_tc_flow_006_*`, `::test_tc_ai_007_*`, `::test_upstream_insufficient`, `::test_tc_flow_009_*`; corte del ciclo sin LLM, independiente del motivo (`src/swingpilot/engines/cycle.py:88-90`): `::test_feat_022_no_setup_cycle_makes_zero_llm_calls`; candidato a la síntesis: `::test_feat_022_full_cycle_*`; síntesis inconsistente: `::test_feat_022_inconsistent_synthesis_no_proposal`. |
| AC-022-4 | MET con **observación O-22a** | `unit/test_engines.py::test_feat_022_full_cycle_*` (estrategia ID/versión, E3, `snapshot_id`); versiones de motor y de prompt obligatorias por esquema (`engine_version` en B.0; `prompt_version` en `src/swingpilot/contracts/agents.py:97`, `unit/test_orchestrator.py:191`). O-22a: `data_refs` lleva `snapshot_id`, no el hash (`src/swingpilot/engines/common.py:49-52`); el id resuelve al manifiesto con su SHA-256, lo que basta si se acepta «id/hash» como alternativa. |
| AC-022-5 | MET | `unit/test_engines.py::test_feat_022_full_cycle_*` (`get_chain(...).complete`, 9 mensajes), `::test_tc_ac_07_deterministic_part_is_reproducible`. |
| AC-022-6 | EXCLUIDO | QA propia (DEC-035 §2). |
| AC-022-7 | MET | `unit/test_ai_provider.py::test_decision_synthesis_is_sonnet_and_analysts_haiku`, `::test_success_records_model_usage_and_structured_request` (effort `medium`). Revalidar tras AC-022-6: el árbol de trabajo modifica `ai/provider.py`. |

## 3. Puntos concretos

**(a) Cableado de producción del `EvidenceProvider` — IMPL-5, no IMPL-3.** El mecanismo de AC-020-2 está implementado y cableado en el motor (`src/swingpilot/engines/strategy.py:103-104, 286-290`); sin proveedor, Paper/Live con APPROVED falla cerrado con `ELIGIBILITY_UNDETERMINED`, y está probado. Lo pendiente es *construir* un `EvidenceProvider` con rutas absolutas en una raíz de composición de ejecución. En `src` no hay ninguna (ni `StrategyEngine(` ni `DecisionCycle(` fuera de pruebas), y ET-10 solo aplica en Paper/Live: Paper Trading es la fase 5 (`implementation/architecture.md:280`). Brecha documental: `depends_on_later_phases` de FEAT-020 (`feature_list.json:2516`) no lo declara, y su `acceptance_criteria_status` (`:2520`) sigue diciendo «B9/ET-10 sin commit» (ya en `37eb08a`).

**(b) AC-019-4: cubierto; el registro «bloqueado por CR-018» está obsoleto.** CR-018 está APROBADA y APLICADA (contrato v1.6, DEC-019). El esquema B.3 existe y se valida en cada emisión, y las tres pruebas de la matriz pasan. Hay que corregir en `feature_list.json` `evidence.pending` (`:2388`), `notes` (`:2403`, «sigue IN_PROGRESS por AC-019-4») y `contract_gaps_pending` (`:2405`, «no definido … borrador»).

**(c) QA3E-01: resuelto en sustancia.** El hallazgo era que la inconsistencia no se registraba en el EventStore (`harness/verification/IMPL-3_QA_engines.md:20`). Ahora sí se registra con `PROPOSAL_NORMALIZATION_REJECTED` (CR-019 APROBADA y APLICADA, contrato v1.7), con causa en E8, destino Audit y sin campos operativos. Lo prueban `unit/test_engines.py::test_feat_022_inconsistent_synthesis_no_proposal` (comprueba el store) y `::test_tc_norm_002/004/005`, `::test_cr019_*`. Solo falta el visto bueno formal del propietario; el texto «pendiente de revisión del propietario» (`feature_list.json:2587`) puede cerrarse con esta QA. La única brecha relacionada es el GAP-TEST de `strategy_version` (AC-021-2).

**(d) G4 con alcance IMPL-3** (`harness/gates/gate_status.json:55`; su PASS actual cubre solo IMPL-1 e IMPL-2). Evidencia que falta registrar:
1. La ejecución de `pytest tests/unit tests/security` en el HEAD de cierre (recuento, duración, commit), anotada en `gate_status.json` o en `progress.md`. La de esta QA vale como base si el HEAD de cierre no cambia código fuera de AC-022-6; si cambia, hay que repetirla.
2. Evidencia de integración de IMPL-3. Pruebas: la corrida real autorizada de AC-022-6 (DEC-035 §2), con archivo de resultados en `tests/integration/results/` (eventos E1..E9, costo, libro), y la evaluación de Train de EXP-0002 sobre SNAP-0001 (WP-2, reproducible con `--metrics-only`). Hoy `tests/integration/` no contiene ninguna prueba de IMPL-3: el ciclo E1..E9 solo se prueba con datos sintéticos.
3. La QA propia de AC-022-6 y este informe, citados como verificación independiente.
4. Opcional, recomendable: una prueba de integración del ciclo con velas de SNAP-0001 (solo `train_val`) y agentes con fixtures. Ejercitaría la rama «velas de la snapshot» de AC-022-2 sin costo.

## 4. Lista de brechas

| ID | Tipo | Ubicación | Acción |
|---|---|---|---|
| QAC-01 | GAP-TEST (menor) | `tests/unit/test_engines.py:503-505` | Añadir el caso `{"strategy_version": "9.9.9"}` → `affected_fields == ["strategy_version"]` (AC-021-2). |
| QAC-02 | Documental | `feature_list.json:2516`, `:2520` | FEAT-020: declarar en `depends_on_later_phases` «IMPL-5: cableado de producción del EvidenceProvider (ET-10 en Paper/Live)»; corregir «B9/ET-10 sin commit». |
| QAC-03 | Documental | `feature_list.json:2388`, `:2403`, `:2405` | FEAT-019: retirar el bloqueo por CR-018 y la brecha contractual de E3. |
| QAC-04 | Documental | `feature_list.json:1897`, `:2164`, `:2196`, `:2408` | FEAT-017/019: «implementación y verificación independiente PENDIENTES» de CR-023/024/025 queda superado por esta QA. |
| QAC-05 | Documental / decisión | `feature_list.json:2306-2307`, `:2315-2316`; DEC-035 §1 | FEAT-018: sustituir `blocked_by` por el `scope_cut`; que el propietario confirme que el recorte cubre también la implementación del clasificador D1 (O-18a). |
| QAC-06 | Documental | `feature_list.json:2587` | FEAT-021: QA3E-01 resuelto (§3 c). |
| QAC-07 | Observación | `src/swingpilot/engines/common.py:49-52` | AC-022-4: decidir si `snapshot_id` basta o se añade el SHA-256 del manifiesto a `data_refs`. |
| QAC-08 | Evidencia de gate | `harness/gates/gate_status.json:55` | G4 IMPL-3: registrar lo indicado en §3 (d). |
