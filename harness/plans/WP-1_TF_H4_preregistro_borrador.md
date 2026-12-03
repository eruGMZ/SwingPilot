# WP-1 — Borrador de preregistro exploratorio del piloto Trend Following H4

**Fecha:** 2026-12-03 (revisión 3: D6 y umbrales aprobados en DEC-030; revisión 2: DEC-029)
**Estado:** **BORRADOR — NO CONGELADO.** Este documento **NO es una congelación ni un preregistro** (no hay SHA-256 en PREREGISTERED), **NO autoriza ninguna evaluación** (ni Train, ni Walk-Forward, ni OOS, ni LOCKBOX), no crea EXP-0002, no genera hashes definitivos, no implementa FEAT-020 y no modifica implementación, contrato, gates, `feature_list.json` ni estados de FEAT.
**Autoridad:** DEC-028 (v1 = Paper + G7); **DEC-030** (D6, parámetros estadísticos y umbrales); **DEC-029** (parametrización aprobada; opciones recomendadas aprobadas; D5 y D7 autorizadas como decisiones, no como ejecución).
**Base:** `0f26fe3`; contrato v1.14; SNAP-0001 (desarrollo); CONF-010 RESOLVED.
**Fuentes:** DEC-017 Q43; DEC-018 d.4; DEC-021; DEC-022; DEC-028; DEC-029; CR-020; CR-023 §C.3–C.5; `feature_list.json` FEAT-017 (AC-017-3..14), FEAT-020 (AC-020-8); `requirements.md` REQ-G-001, REQ-G-103, REQ-G-106, REQ-G-109, REQ-G-P17; `docs/policies/RISK_POLICY.md`; `harness/verification/IMPL-3_EXP-0001_procedencia.md`; preregistro v4 de EXP-0001 (`trading-bot@21c5f25:backtest/experiments/EXP-0001/preregistration.md`, solo lectura).

**Leyenda:** **APROBADO** (DEC/REQ/AC o tabla del propietario) · **DERIVADO** (consecuencia directa, sin elección nueva) · **PENDIENTE** (no se asume) · **RIESGO** · **FUERA**.

---

## 0. Autorización de parametrización recibida (Authorization of Parameterization Received)

Registrada en **DEC-029** (2026-12-02). Tabla aprobada, transcrita exactamente:

| Parámetro | Valor aprobado |
|---|---|
| Familia | Trend Following |
| Temporalidad principal | H4 |
| Instrumento | BTC/USDT, spot, long-only |
| Entrada | EMA200: cierre H4 por encima de la EMA200 |
| ADX | Wilder, periodo 14 |
| Umbral ADX | Según configuración |
| ATR | Wilder, periodo 14 |
| Vela de entrada | Apertura de la vela H4 siguiente a la señal |
| Salida | Solo trailing stop basado en ATR |
| Ajuste del stop | Solo puede moverse hacia arriba |
| Salida administrativa | Cierre al final de la partición Train |
| D1 | No usar |
| H1 | No se usa |
| Velas | Solo velas H4 cerradas |
| Datos faltantes | NaN explícitos; sin interpolación |
| Comisión | La mayor entre la comisión real y 0.10% por lado |
| Slippage | 0.10% adverso |
| Calentamiento | 200 velas H4 válidas |
| Partición | Solo Train de SNAP-0001 |
| Corte de Train | `open_time` anterior a 2024-03-15T00:00Z |
| Modelo | Exploratorio, no confirmatorio |
| Estado final permitido | REJECTED o INCONCLUSIVE |
| APPROVED | Prohibido |

**Configuraciones A–D** (las cuatro se incluyen en el preregistro):

| Configuración | ADX | Múltiplo ATR |
|---|---:|---:|
| A — Primaria | 25 | 2.0 |
| B | 20 | 2.0 |
| C | 25 | 1.5 |
| D | 25 | 3.0 |

Antecedentes: 8 pares. Configuraciones del piloto: 4 pares. **`N_pre` esperado: 12.**

**Exclusión de FX histórico:** el tipo de cambio histórico **MXN/USDT y USDT/MXN queda excluido** del preregistro, del diseño de la estrategia y del backtest histórico. El piloto mide resultados y riesgo **directamente en USDT**. No se introduce un segundo par de trading. FX en tiempo real para Paper/Live: diferido a una fase de implementación posterior.

**D1 y H1:** no se usan.

**Huecos de datos (redacción del propietario):**
- Sin posición abierta: reiniciar el calentamiento y contar 200 velas válidas consecutivas.
- Con posición abierta: mantener el stop vigente; aplicarlo solo si la primera vela válida posterior alcanza el precio de salida; marcar la operación `gap_affected`; no inventar precios ni velas; informar los resultados por separado, con todas las operaciones y excluyendo las afectadas por huecos.

**P6 obligatorio:** antes de validar rendimiento, la evaluación P6 documenta en qué medida la incertidumbre de las ranuras NaN afecta a posiciones, stops, objetivos y estimaciones de resultado.

**D5 y D7:** autorizadas en DEC-029 como decisiones (uso y orden del piloto; configuración del piloto). **No** autorizan la ejecución.

**PENDIENTES (revisión 2) — resueltos en DEC-030 (2026-12-03):** `label_horizon_months` = 2; mínimo 30 operaciones de A (si no, INCONCLUSIVE); Sharpe por operación con `periods_per_year = 12·r_A`; IC 95% exacto de Poisson para `r`; línea base buy-and-hold neta de costes (informativa); bootstrap 10000 / 20261202 / 3; capital 10,000 USDT; **D6 RESUELTA** (§7.1). Siguen excluidos/diferidos: MXN/USDT histórico (excluido) y FX en tiempo real (diferido).

**Estado:** borrador, **no congelado**.

---

## 1. Resumen ejecutivo

- **Qué es:** experimento nativo **exploratorio de estimación de tasa** (`TRADE_RATE_PILOT`, CR-023 §C.3) de la hipótesis Trend Following H4 (DEC-017 Q43). ID previsto: EXP-0002 (**no creado**).
- **Para qué:** medir sobre Train la tasa de operaciones `r`, por configuración y agregada, que exige el preregistro confirmatorio posterior (AC-017-4: `H_dev,min = max(38; 100/r)`, `L ≥ k·30/r`), y probar el pipeline con datos sellados reales.
- **Qué no es:** no es confirmatorio, no transita a OOS_EVALUATION, nunca es APPROVED (CR-023 §C.3.4; DEC-029), no acredita rendimiento sin P6, **no es EXP-0001** (procedencia, no herencia).
- **Datos:** solo Train de SNAP-0001 (`2017-08-17T00:00Z ≤ open_time < 2024-03-15T00:00Z`, ~79 meses). Train+Val y el Walk-Forward 24/2/6 pertenecen a un preregistro posterior.
- **Qué falta para congelar:** los PENDIENTES de §0 (incluido D6), la implementación de la estrategia (FEAT-020) con QA independiente, y una autorización expresa de congelación.

---

## 2. Estado autorizado de FEAT-017 y FEAT-020

| FEAT | Estado | `blocked_by` | Lectura |
|---|---|---|---|
| FEAT-017 | IN_PROGRESS | AC-017-10 (`feature_list.json:1897`) | Las tres condiciones de AC-017-10 constan cumplidas: (a) D1 RESUELTA (`IMPL-3_EXP-0001_procedencia.md` §6); (b) D3 CERRADA (I1) y (c) SNAP-0001 verificada (I2) (`progress.md`, D4-CLOSE). **`blocked_by` desactualizado;** actualizarlo es decisión del propietario (no se hace aquí). |
| FEAT-020 | IN_PROGRESS | AC-020-8 (`feature_list.json:2506`) | AC-020-8 exige el piloto como estrategia RESEARCH usable en backtest y no elegible en Paper/Live (`feature_list.json:2453`). La estrategia no existe por diseño hasta preregistrarse (`src/swingpilot/engines/strategy.py:5`). |

---

## 3. Tabla de parámetros

| # | Parámetro | Valor | Estado | Fuente |
|---|---|---|---|---|
| P01 | Universo | BTC/USDT spot Binance, long-only | APROBADO | REQ-G-001; DEC-029 |
| P02 | Hipótesis | Trend Following H4: EMA200, ADX14, trailing stop ATR | APROBADO (hipótesis de investigación) | DEC-017 Q43 |
| P03 | EMA | 200 velas H4; filtro `close[t] > EMA200[t]` | APROBADO | DEC-029 |
| P04 | Cálculo EMA | Exponencial estándar, α = 2/201, inicialización con la media simple de las primeras 200 del tramo (`tf_h4.ema_sma_seed`; **no** `indicators.ema`, que siembra con el primer valor) | APROBADO | DEC-031 §1 |
| P05 | ADX | Wilder, periodo 14; comparación estricta `ADX14 > umbral`. Convención de siembra (declarada en el preregistro): recursión de Wilder α = 1/14 sembrada con el primer valor, local al tramo (`indicators.adx`; residuo ~1e-5 relativo tras 200 velas frente a la siembra por media simple) | APROBADO (convención: DEC-031, anexo de aceptación) | DEC-029; DEC-031 |
| P06 | Umbral ADX | 25 (A, C, D); 20 (B) | APROBADO | DEC-029 |
| P07 | ATR | Wilder, periodo 14. Misma convención de siembra que P05 (`indicators.atr`; residuo ~1e-6) | APROBADO (convención: DEC-031, anexo de aceptación) | DEC-029; DEC-031 |
| P08 | Múltiplo ATR | 2.0 (A, B); 1.5 (C); 3.0 (D) | APROBADO | DEC-029 |
| P09 | Stop inicial | `open[t+1] − ATR_mult × ATR14[t]` | DERIVADO (confirmar al congelar) | EXP-0001 §3.4 |
| P10 | Ajuste del trailing | Al cierre de cada vela: `nuevo = max(stop_vigente, close − ATR_mult × ATR14)`, vigente desde la vela siguiente; solo sube | APROBADO (solo sube) + DERIVADO (fórmula y vigencia) | DEC-029; RISK_POLICY (`P_stop nuevo ≥ P_stop inicial`) |
| P11 | Salidas | Solo trailing stop ATR; cierre administrativo al fin de Train (`end_of_data`) | APROBADO | DEC-029 |
| P12 | D1 / `regime_declaration` | D1 no se usa; régimen no usado (`UNCLASSIFIED`) | APROBADO (D1) + DERIVADO (declaración) | DEC-029; DEC-018 d.1 |
| P13 | H1 | No se usa | APROBADO | DEC-029 |
| P14 | Temporalidades | `["H4"]` | DERIVADO | DEC-029 |
| P15 | Vela de entrada | Señal al cierre de la vela H4 `t` (cerrada); entrada al `open[t+1]` sin ajuste por gap | APROBADO | DEC-029; AC-017-6 |
| P16 | Velas | Solo velas H4 cerradas | APROBADO | DEC-029; REQ-G-109 |
| P17 | Datos faltantes | NaN explícitos, sin interpolación; regla de huecos de §0 | APROBADO | DEC-029; CR-026 |
| P18 | Calentamiento | 200 velas H4 válidas consecutivas; reinicio tras hueco sin posición | APROBADO | DEC-029 |
| P19 | Comisión | `max(real, 0.10%)` por lado | APROBADO | DEC-029; AC-017-6 |
| P20 | Slippage | 0.10% adverso (stop y hueco a la apertura) | APROBADO | DEC-029; AC-017-6 |
| P21 | `execution_model` congelado | `asdict(ExecutionModel())` = comisión 0.001, slippage 0.001 (`backtest.py:46-47`) | DERIVADO | DEC-028 p.5 (O3) |
| P22 | Moneda de medida | USDT; sin conversión FX | APROBADO | DEC-029 p.4 |
| P23 | Capital inicial simulado (USDT) | 10,000 USDT (escala de P&L y mínimos de orden; no afecta a `r` ni a métricas en R) | APROBADO | DEC-030 A |
| P24 | Riesgo por operación | 1.5% del equity (no figura en la tabla de DEC-029; viene de la política) | APROBADO por RISK_POLICY:34 (confirmar al congelar) | RISK_POLICY |
| P25 | Frecuencia máxima | 8 operaciones/mes por fecha de apertura; una posición a la vez (no figura en la tabla de DEC-029) | APROBADO por RISK_POLICY:45 (confirmar al congelar) | RISK_POLICY; REQ-G-004 |
| P26 | Horizonte swing | 2 días a 2 semanas (descriptivo); sin límite de permanencia (salida solo por trailing) | APROBADO | REQ-G-001; DEC-029 |
| P27 | `label_horizon_months` | 2 (= embargo); se informan permanencias y operaciones > 2 meses | APROBADO | DEC-030 A |
| P28 | `wf_design` | Campo obligatorio con los valores contractuales 24/2/6/6, ≥ 2 ventanas; **no se ejecuta en el piloto** | APROBADO (valores) + DERIVADO (no aplicable) | AC-017-5; CR-023 §C.3.3 |
| P29 | Partición | Solo Train de SNAP-0001; `open_time < 2024-03-15T00:00Z` | APROBADO | DEC-029 |
| P30 | `independence_boundary` | `{"confirmatory_eligible": false, "purpose": "TRADE_RATE_PILOT", "access_scope": "TRAIN_ONLY"}` | APROBADO (forma exacta) | CR-023 §C.3.1; `boundary.py:35` |
| P31 | `observed_trade_rate_per_month` | `"ESTIMATED_BY_THIS_EXPERIMENT"` | APROBADO | `boundary.py:34` |
| P32 | `min_history` | `{"exempt": "TRADE_RATE_PILOT"}` | APROBADO | `boundary.py:36` |
| P33 | Configuraciones planificadas | A, B, C, D | APROBADO | DEC-029 p.2 |
| P34 | `candidate_selection_rule` | `PRIMARY A` | DERIVADO (A primaria) | DEC-029; CR-020 §C.3.4 |
| P35 | `config_sha256` | Se declararán sobre el contenido final **al congelar**; no se generan en este borrador | DERIVADO | DEC-028 p.6; DEC-029 |
| P36 | `trials_count` | G = 8 (H_doc 4 + H_bound 4), E = 0, planificadas 4 → `N_pre = 12` | APROBADO (esperado) | DEC-021; DEC-022; DEC-029 |
| P37 | Antecedentes | `["EXP-0001", "ANT-MR-H1"]` | APROBADO | AC-017-13; DEC-022 |
| P38 | Número mínimo de operaciones / suficiencia | A < 30 operaciones en Train o P6 no aprobada ⇒ INCONCLUSIVE; si no, REJECTED; `r ≥ ~0.91` como indicador de viabilidad | APROBADO | DEC-030 A |
| P39 | Métricas | `r` por configuración y agregada (operaciones/mes por fecha de apertura); PF, expectancy, DD y Sharpe solo descriptivos | DERIVADO | CR-023 §C.3.6 |
| P40 | `sharpe_definition` | Por operación (media/desv. ddof=1 de retornos de equity al 1.5%), `periods_per_year = 12·r_A`; descriptivo | APROBADO | DEC-030 A |
| P41 | `statistical_tests` y bootstrap | IC 95% exacto de Poisson (Garwood) para `r`, `r` por año, índice de dispersión (> 1.5 ⇒ bootstrap por bloques sobre meses); bootstrap 10000 / 20261202 / 3 | APROBADO | DEC-030 A |
| P42 | Línea base ingenua | Buy-and-hold del mismo Train neto de un viaje de ida y vuelta de costes; informativa | APROBADO | DEC-030 A; AC-017-8 |
| P43 | Estado final | REJECTED o INCONCLUSIVE; APPROVED prohibido | APROBADO | DEC-029; CR-023 §C.3.4 |
| P44 | FX, OOS, LOCKBOX, WF, Live, IA, segundo par | No | FUERA | DEC-029 |

---

## 4. Resolución de las opciones del borrador anterior

Todas las opciones recomendadas quedaron **APROBADAS** en DEC-029 (punto 3):

| Opción | Elegida | Coincide con la tabla del propietario |
|---|---|---|
| O-CFG | CFG-1: A–D | Sí |
| O-ATR | ATR-1: ATR14 Wilder | Sí |
| O-EXIT | EXIT-1: solo trailing + `end_of_data` | Sí |
| O-D1 | D1-0: sin D1 | Sí |
| O-H1 | H1-0: sin H1 | Sí |
| O-GAP | GAP-2 con la redacción del propietario (§0) | Sí |

**Concreción derivada de la regla de huecos** (a confirmar al congelar): en la primera vela válida tras un hueco con posición abierta se aplica el modelo de ejecución de AC-017-6: si `open ≤ stop_vigente`, salida al `open` con slippage 0.10% adverso (hueco a la apertura); si `open > stop_vigente` y `low ≤ stop_vigente`, salida al stop con slippage adverso; si no, la posición continúa y el trailing se recalcula al cierre. Ningún precio ni vela del periodo NaN se usa ni se imputa.

---

## 5. Integridad de datos y partición

1. Fuente única: `research/snapshots/SNAP-0001.json` (`kind: development`, `D_dev = 2026-11-01`, Parquet `train_val` SHA-256 `f06edf64…9c86`). Verificación física (`verify_snapshot`) y vinculación del manifiesto en el preregistro (`snapshot_id`, `train_val_sha256`, `d_dev`, `manifest_sha256`, política de exclusión) antes de congelar.
2. Acceso **solo Train** (`open_time < 2024-03-15T00:00Z`) mediante el cargador de desarrollo; sin Validation, snapshots de evaluación ni `FinalEvaluationGrant` (CR-023 §C.3.3).
3. Velas H4 **nativas** de Binance (`kline_4h`), no agregadas desde H1 como en EXP-0001 (RIESGO R5).
4. Indicadores sin look-ahead (AC-017-7); calentamiento dentro de Train.
5. Sin modificación del corte ni del sellado; sin particiones nuevas; sin OOS ni LOCKBOX.
6. Inventario de exposición: EXP-0001 diseñó su Train sobre 2023-05-01 → 2025-11-07; solapa el Train de SwingPilot entre ~2023-06-03 y 2024-03-14 (RIESGO R1). Se declara en `limitations`.
7. SNAP-0001 H4: 37 ranuras NaN (incluidas 21 exclusiones C3); regla de §0 y evaluación P6.

---

## 6. Contenido de la configuración congelable (sin hashes)

Forma propuesta del contenido canónico por configuración (ejemplo A). El `config_sha256` = `sha256(canonical_json(contenido))`, el mismo cálculo que `begin_evaluation` (DEC-028 p.5), **se calcula solo al congelar**, sobre el contenido final aprobado. Este borrador no genera ni publica hashes.

```json
{"config_id":"A","entry":{"adx_comparison":"gt","adx_period":14,"adx_threshold":25,"ema_period":200,"fill":"next_bar_open"},"exit":{"atr_multiplier":2.0,"atr_period":14,"signal_reversal_exit":false,"stop":"trailing_ratchet_close"},"signal_timeframe":"H4","strategy_family":"TREND_FOLLOWING","warmup_bars":200}
```

B, C y D difieren solo en `adx_threshold` y `atr_multiplier` (§0). El esquema del contenido es propuesta del Orquestador (no hay esquema contractual de configuración); confirmar al congelar.

---

## 7. Contabilidad y criterios del piloto

| Componente | Valor | Nota |
|---|---|---|
| H_doc (ANT-MR-H1: A, B, E1, E2) | 4 | DOCUMENTED_EVALUATED; resultados originales no recuperados |
| H_bound (EXP-0001: A, B, C, D) | 4 | CONSERVATIVE_BOUND; **no** son ejecuciones verificadas |
| E (pares nativos evaluados) | 0 | Registro real |
| Planificadas | 4 | Cuentan al empezar su evaluación aunque se abandonen (TC-ML-020) |
| **`N_pre`** | **12** | Entra en el `N_pre` del confirmatorio posterior (CR-023 §C.3.5) |

Los pares del piloto (`EXP-0002/A..D`) son distintos de los de EXP-0001 y no se deduplican contra la cota. Cada evaluación pasa por `begin_evaluation` con contenido, `execution_model` y `costs` vinculados (O3/O4).

**Criterios:**
- **Producto:** `r` por configuración y agregada, con número de operaciones, meses efectivos de Train y operaciones `gap_affected`; resultados con todas las operaciones y sin las afectadas por huecos (DEC-029 p.3).
- **INCONCLUSIVE / REJECTED (DEC-030 A):** INCONCLUSIVE si A tiene < 30 operaciones cerradas en Train o si P6 no está aprobada; en otro caso REJECTED. `r ≥ ~0.91` op./mes (con ~110 meses de Train+Val, `H_dev,min = max(38; 100/r)`) se informa como **indicador de viabilidad**, no como estado.

### 7.1 D6 aprobado (DEC-030)

| Ámbito | Parámetro | Valor |
|---|---|---|
| Piloto | Sharpe | Por operación; `periods_per_year = 12·r_A`; descriptivo |
| Piloto | Pruebas sobre `r` | IC 95% exacto de Poisson; `r` por año; índice de dispersión (> 1.5 ⇒ bootstrap por bloques sobre meses) |
| Piloto | Bootstrap | 10000 / seed 20261202 / bloque 3 |
| Piloto | P6 | NaN que solapan posiciones; `gap_affected` (número, % de R); `r`, PF, expectancy con y sin ellas; horquilla de salida por operación afectada; reinicios por huecos |
| Confirmatorio | `k` | 1.5 con `r_A` puntual |
| Confirmatorio | `dsr_min_probability` | 0.95 |
| Confirmatorio | `sr_variance_across_trials` | Varianza (ddof=1) del Sharpe por operación de A–D en el Train del piloto, suelo 1/T_A |
| Confirmatorio | Bootstrap / `periods_per_year` / línea base | 10000/20261202/3; `12·r_A`; buy-and-hold de la ventana (como está implementado) |
| Confirmatorio | Sin cambios | 100/30/30; PF ≥ 1.3; expectancy ≥ 0.10 R; DD ≤ 20%; Sharpe OOS ≥ 0.8; IC bootstrap > 0 |

No se fijan ahora: `L_oos`, `L_lb`, `B` (dependen de `r`). Requerirían CR o decisión adicional: Sharpe por calendario, límite de permanencia, línea base neta de costes en el confirmatorio.
- **Nunca APPROVED.** PF, expectancy, DD y Sharpe son descriptivos; no acreditan rendimiento sin P6 y no se comparan con los umbrales de AC-017-8 (aplican al confirmatorio).

---

## 8. Procedimiento exacto de congelación posterior (no se ejecuta)

1. **Confirmaciones restantes:** P04, P09, P10 (fórmula), P24, P25 y el esquema de §6; decidir la actualización de `blocked_by` de FEAT-017. (P23, P27, P38, P40–P42, D6 y el plan P6: **resueltos en DEC-030**.)
2. **FEAT-020 (autorización separada):** implementar la estrategia RESEARCH TF H4, no elegible en Paper/Live, con pruebas de truncado (AC-017-7) y de cada regla de §0/§3, incluida la de huecos; QA independiente.
3. **Autorización expresa de congelación.**
4. Crear el experimento en el registro (IDEA → DESIGN) con el ID aprobado.
5. Componer el contenido con todos los `REQUIRED_FIELDS` (`preregistration.py:45-54`) y P30–P32; vincular el manifiesto de SNAP-0001.
6. Calcular los `config_sha256` definitivos y declararlos en `model_config`.
7. `freeze()` → SHA-256; almacén `research/preregistrations/<eid>/<sha256>.json` (CR-023 §C.4.1).
8. Transición a PREREGISTERED con ET-1 (`build_freeze_check`), `trials_accounting` (`N_pre = 12`) y `candidate_selection_rule`.
9. Commit autorizado. **La evaluación de Train es WP-2 y requiere autorización separada.**

## 9. Lista de verificación previa a la congelación

- [x] Parametrización, configuraciones A–D y opciones aprobadas (DEC-029).
- [x] D5 y D7 autorizadas como decisiones (DEC-029 p.6–7).
- [x] D6 y los PENDIENTES de DEC-029 p.8 resueltos (DEC-030).
- [x] Plan P6 aprobado (DEC-030 A); su ejecución y aprobación de resultados, antes de acreditar rendimiento.
- [x] Confirmar P04, P09, P10, P24, P25 y el esquema de §6. — DEC-031 §1; contenido = `tf_h4.build_config` (EXP-0002 `entry_rules`/`exit_rules`/`model_config.configurations`).
- [x] `verify_snapshot(SNAP-0001)` exit 0; hashes idénticos a D4-CLOSE. — 2026-12-03, antes y después de congelar: `train_val` `f06edf64…9c86`, manifiesto `a61d8a61…ef78`; vinculados en `snapshot` con `exclusion_binding`.
- [x] P30–P32 con las formas exactas del piloto. — `boundary.PILOT_BOUNDARY`, `PILOT_RATE`, `PILOT_MIN_HISTORY`; `trade_rate_source = "train_only"`; `independence_error` sin error.
- [x] `trials_accounting(EID, ["A","B","C","D"])` reproduce `N_pre = 12` con el registro real. — H_doc 4, H_bound 4, E 0, planned_new 4; recalculado por el registro en la transición PREREGISTERED (ET-1 PASS, SHA `20e6be18…ee9c`).
- [x] `config_sha256` calculados sobre el contenido final; `execution_model`/`costs` = P19–P21. — A `86caa6cd…2d99`, B `c65dbfa9…eba0`, C `eb243865…1b4d`, D `d8b7470a…7ca7`; `execution_model` = `asdict(ExecutionModel())` (0.001/0.001); `costs` = comisión `max(real, 0.001)` por lado, slippage 0.001 adverso.
- [x] Estrategia TF H4 (FEAT-020) implementada, sin look-ahead, con QA independiente. — DEC-031 anexo de aceptación; `strategy_id` `TF_H4_A..D`, versión 0.1.0 (DEC-032 §2).
- [x] Antecedentes e inventario de exposición (§5.6) en `limitations`; exclusión de FX declarada. — `antecedents` = EXP-0001, ANT-MR-H1; R1–R6 en `limitations`; FX en `universe` y `limitations`.
- [x] Sin acceso a Validation, OOS, LOCKBOX, credenciales privadas ni IA. — Solo se hashearon los archivos en `verify_snapshot`; no se cargaron velas ni se ejecutó ningún backtest/WF.

## 10. Contraste con AC-017-10 y AC-020-8

| Criterio | Resumen | Situación |
|---|---|---|
| AC-017-10 | No preregistrar el piloto hasta (a) D1, (b) D3/I1, (c) D4/I2 | (a), (b), (c) cumplidas; D5/D7 autorizadas (DEC-029); D6 resuelta (DEC-030). Faltan las confirmaciones de §8.1, FEAT-020 y la autorización de congelación. `blocked_by` desactualizado (§2). |
| AC-017-11 | Backtest piloto reproducible solo sobre Train, no confirmatorio, contabilizado; requiere O3/O4 | O3/O4 cumplidas. Diseño conforme (P29–P32). Ejecución: WP-2. |
| AC-020-8 | Piloto TF H4 como estrategia RESEARCH usable en backtest, no elegible en Paper/Live | Definido aquí; **no implementado**. No satisfecho. |

## 11. Riesgos metodológicos

- **R1 — Exposición previa:** EXP-0001 y la Fase 0 vieron 2023-05 → 2025-11. Se declara; para el confirmatorio, la independencia viene solo de la frontera `B` (CR-023 §C.4).
- **R2 — Antecedente no verificado:** resultados de EXP-0001 desconocidos; no se usan para elegir (se replica la rejilla completa).
- **R3 — Huecos:** 37 ranuras NaN en H4; la salida real durante un hueco es incierta (regla de §0, P6).
- **R4 — Horizonte:** la salida solo por trailing puede superar las 2 semanas de REQ-G-001; se informa la distribución de permanencias.
- **R5 — Velas H4 nativas** frente a agregadas desde H1 en EXP-0001: comparabilidad parcial.
- **R6 — No estacionariedad:** Train 2017–2024 abarca ciclos distintos; informar `r` por año.
- **R7 — Tamaño mínimo de orden:** con capital pequeño y 1.5% de riesgo, los mínimos de Binance pueden impedir operaciones reales; no limita `r` en backtest, pero el confirmatorio debe considerarlo (capital en USDT PENDIENTE).
- **R8 — Grados de libertad:** toda regla o configuración adicional cuenta en `N_pre`.

## 12. Fuera de alcance

Congelación, hashes definitivos, creación de EXP-0002, implementación de FEAT-020, backtests, Walk-Forward, OOS, LOCKBOX, evaluaciones reales, preregistro confirmatorio, frontera `B` y longitudes de ventana, FX histórico o en tiempo real, pares adicionales, gasto de IA, Paper, Live, órdenes reales, credenciales privadas, cambios en `implementation/`, `feature_list.json`, contrato, gates o estados de FEAT, commit y push.

---

**Estado: borrador, NO congelado. Este documento no constituye una congelación ni una autorización de evaluación.**
