# Reevaluación de G4 con alcance IMPL-1..IMPL-3 (FEAT-015..022)

**Fecha:** 2026-12-03 · **Autoridad:** DEC-035 paso 4 · **Revisor:** sesión «QA independiente» (Opus), solo lectura salvo este informe.
**Base revisada:** HEAD `b50ef83`. **Criterio G4** (`harness/gates/gate_status.json:57`): todas las funcionalidades implementadas tienen pruebas unitarias y de integración ejecutadas, con evidencia registrada.
**Lista de comprobación:** `IMPL-3_QA_cierre.md` §3 (d).

## Veredicto

**G4 PASS CON OBSERVACIONES (alcance IMPL-1..IMPL-3).** Ninguna observación bloquea la aprobación de FEAT-017..022 → DONE por el propietario; se recomienda corregir antes los registros O-G4-1 y O-G4-2, que son solo documentales.

## (d.1) Suite en el HEAD de cierre

- `git archive b50ef83` en el scratchpad, con `var/snapshots` copiado (solo lectura). Sin `.env`, y con `RUN_ANTHROPIC_LIVE`, `RUN_BINANCE_PUBLIC_LIVE` y `ANTHROPIC_API_KEY` retirados del entorno.
- `pytest tests/unit tests/security tests/integration`: **2002 passed, 5 skipped, código 0, 488.86 s**. Coincide con la cifra del Lead (2002/5).
- Los 5 skips son las pruebas live opt-in (`test_anthropic_live.py` ×3, `test_binance_public_live.py` ×2). Las 2 pruebas de SNAP-0001 **corrieron**: se confirmó aparte, con 2 passed.
- `var/` real intacto: md5 de `var/ai_budget.db` igual antes y después (`457df9ad…`).

## (d.2) Integración

| Evidencia | Qué acredita | Juicio |
|---|---|---|
| `tests/integration/test_feat022_cycle_snap0001_train.py` | Velas reales de SNAP-0001, solo Train (`open_time < train_end`). Usa la estrategia real `TF_H4_A`, agentes con fixtures y red bloqueada (se comprueba que no hay intentos de conexión). NO_SETUP: 0 llamadas LLM. Candidato: síntesis y E9, con los 9 eventos encadenados, `get_chain().complete`, B.0 validado y `snapshot_binding` con el SHA-256 real del manifiesto. | Cubre la rama «velas de la snapshot» de AC-022-2 y AC-022-1/4/5 de extremo a extremo hasta E9. **Suficiente.** |
| `tests/integration/results/FEAT-022_real_2026-12-03T191926Z.json` (FEAT022-R1, DEC-036) | Una corrida real con 4 llamadas, Haiku ×3 y Sonnet ×1 (AC-022-7). El costo por llamada suma USD 0.0329644, igual a `used_usd` y a `ledger_committed_usd`; reserva 0.3988682, liberado 0.3659038, sin OVERRUN. Hay 8 eventos (E1..E8), todos con el mismo `correlation_id` y con causalidad interna. La síntesis devuelve `INSUFFICIENT_INFO` con `trade_proposal: null` y la normalización `NOT_A_PROPOSAL` → `NO_PROPOSAL`. | Acredita AC-022-6 (libro, reserva y liquidación con LLM real) y la integración real de las Fases 1 a 4. |
| WP-2 EXP-0002 (`WP-2_EXP-0002_*`) | Backtest piloto de Train sobre SNAP-0001, reproducible con `--metrics-only`; QA delta CONFORME CON OBSERVACIONES. | Integración de FEAT-017 sobre datos reales. **Suficiente.** |

**Pregunta del Lead (INSUFFICIENT_INFO sin propuesta).** Sí es suficiente, junto con la prueba de integración con fixtures:
1. AC-022-1 dice «TRADE_PROPOSAL normalizada *si hay candidato*». El candidato existe, pero la síntesis puede rehusar legítimamente. Emitir E9 a la fuerza contradiría Fail-Safe. No llegar a E9 aquí es el comportamiento correcto, no una falta de cobertura.
2. Ningún AC exige que una corrida real llegue a E9. AC-022-2 fija como ejecución por defecto la local con fixtures. AC-022-6 exige control de costo y autorización, y ambos se acreditan.
3. La rama hasta E9 queda ejercitada con velas reales (prueba de integración) y con datos sintéticos (`unit/test_engines.py::test_feat_022_full_cycle_*`).

Límite declarado: la normalización E8 → E9 sobre una salida **real** de Sonnet no está observada. Queda como observación (O-G4-3) y no bloquea.

## (d.3) Verificaciones independientes

- `IMPL-3_QA_cierre.md` (HEAD `73975cf`): CONFORME CON OBSERVACIONES. QAC-01..08 se abordan en v1.27.5/1.27.6 o en este informe (QAC-08).
- `IMPL-3_QA_AC-022-6.md`: NO CONFORME → correcciones → delta-3 CONFORME CON OBSERVACIONES. O-D3-1 y O-D3-2 quedan registradas «antes de una segunda corrida» y no afectan a FEAT022-R1.
- WP-2: QA delta CONFORME CON OBSERVACIONES (`WP-2_EXP-0002_informe_train.md:5`).

## (d.4) `feature_list.json` v1.27.6 — muestreo

Todos los AC de FEAT-017..022 (16 + 6 + 6 + 9 + 5 + 7) aparecen en la evidencia, en un recorte de DEC-035 (FEAT-018 `scope_cut`) o en `depends_on_later_phases` (FEAT-020/021/022). Inconsistencias encontradas:

| ID | Ubicación | Hallazgo |
|---|---|---|
| O-G4-1 | FEAT-022 `blocked_by` | Sigue diciendo «AC-022-6: … no implementadas». Contradice `engines_covered` (v1.27.6). Hay que vaciarlo. |
| O-G4-2 | FEAT-022 `evidence.engines_covered` (AC-022-6) | Dice «E1..E9 encadenados», pero la corrida real emitió E1..E8 (sin E9, por `INSUFFICIENT_INFO`). Debe decir «E1..E8 encadenados». |
| O-G4-3 | — | Normalización E9 sobre una salida real de Sonnet no observada (véase d.2). Puede acreditarse en una corrida futura, con autorización del propietario. |
| O-G4-4 | FEAT-018/021/022 `closure_reconciliation.note` | Siguen con «QA consolidada de cierre … PENDIENTE» y sin el campo `verification` que sí tienen FEAT-017/019/020. |
| O-G4-5 | FEAT-020 `engines_pending`; FEAT-022 `evidence.qa` («QA3E-01 … pendiente de revisión»); campos `suite` de FEAT-017..022 (recuentos de 390–470) | Texto histórico superado por `closure_reconciliation.verification` y por esta ejecución. Conviene marcarlo como superado o actualizar el recuento a 2002/5 en `b50ef83`. |

## Bloqueos para FEAT-017..022 → DONE

Ninguno técnico. Los requisitos de G4 se cumplen: suite verde en el HEAD de cierre, integración registrada y QA independiente. O-G4-1 y O-G4-2 son registros que contradicen la evidencia. Se recomienda corregirlos en el mismo commit que cambie los estados, para que DONE no se apoye en un `blocked_by` vigente ni en una cifra inexacta.
