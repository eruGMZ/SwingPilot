# DEC-030 — D6: parámetros estadísticos y umbrales del piloto TF H4 y del confirmatorio posterior

**Fecha:** 2026-12-03
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** respuestas del propietario en sesión (2026-12-02/03) a la propuesta de D6 elaborada por la sesión «Opus decision manager» (solo lectura) sobre las restricciones recopiladas por «Haiku explorer» y verificadas contra el código por el Orquestador.
**Línea base:** `0f26fe3`; contrato v1.14; DEC-029. **No modifica el contrato** ni requiere CR: todos los valores son parámetros de preregistro que el contrato deja sin valor por defecto (CR-023 §C.5 y §C.8; `acceptance.py:79-81, 120-126`).
**Principio anti-ajuste:** todo se fija **antes** de cualquier resultado del piloto. Lo único que entra después es `r` (Train, D5). `k` y el umbral DSR no se revisan tras ver `r`.

## Hechos de código que condicionan la decisión (verificados)

- La curva de equity es **por operación** (`backtest.py:151-158`; retornos en `window_evaluation.py:287`): el Sharpe del sistema es un Sharpe por operación y `periods_per_year` son operaciones por año.
- La curva empieza en 1.0 y trabaja en R: el capital no cambia `r` ni ninguna métrica en R.
- Salida solo por trailing: la permanencia no está acotada (riesgo frente al embargo de 2 meses, REQ-G-106).

## A. Piloto TF H4 (TRADE_RATE_PILOT, solo Train)

| Elemento | Decisión |
|---|---|
| `label_horizon_months` | **2** (= embargo). Se informa la distribución de permanencias y el número de operaciones con permanencia > 2 meses. |
| Suficiencia / estado final | **INCONCLUSIVE** si la configuración A tiene **< 30** operaciones cerradas en Train o si P6 no está aprobada; en otro caso **REJECTED** (estado terminal del piloto; **nunca APPROVED**). La regla `r ≥ 100/H_disp ≈ 0.91` op./mes se informa como **indicador de viabilidad**, no como estado. |
| `sharpe_definition` | Por operación: media / desviación típica (ddof = 1) de los retornos de la curva de equity con riesgo 1.5%; anualizado con `periods_per_year = 12·r_A`. **Solo descriptivo.** |
| Pruebas sobre `r` | IC 95% exacto de Poisson (Garwood) por configuración y agregado; `r` por año (R6); índice de dispersión de los conteos mensuales; si > 1.5, añadir bootstrap por bloques móviles sobre meses. |
| Línea base ingenua | Buy-and-hold sobre el mismo periodo de Train, neto de un viaje de ida y vuelta de costes. Solo informativa. |
| Bootstrap | `n_resamples = 10000`, `seed = 20261202`, `block_size = 3`. |
| Capital inicial simulado | **10,000 USDT**, declarado solo como escala de P&L y de comprobación de mínimos de orden (sin FX; DEC-029 p.4). |
| **Plan P6** | Por configuración: ranuras NaN que solapan posiciones abiertas; operaciones `gap_affected` (número y % de R); `r`, PF y expectancy con y sin ellas; para cada operación afectada, horquilla de resultados de salida (stop ejecutado al precio del stop frente al `open` de la siguiente vela válida); reinicios de calentamiento y del stop causados por huecos. Debe aprobarse antes de acreditar rendimiento (CR-026 §I). |

## B. Confirmatorio posterior (D6 fijado ahora)

| Elemento | Decisión |
|---|---|
| `k` | **1.5**, aplicado con la estimación puntual `r_A` del piloto (`L_oos, L_lb ≥ 1.5·30/r_A` meses). |
| `dsr_min_probability` | **0.95**. |
| `sr_variance_across_trials` | Varianza muestral (ddof = 1) del Sharpe por operación de A–D en el Train del piloto, con **suelo 1/T_A** (varianza nula del estimador), en unidades por operación coherentes con `deflated_sharpe_probability`. |
| Bootstrap | `10000 / 20261202 / 3` (como el piloto). |
| `periods_per_year` | Regla fijada: `12·r_A` (`r` del piloto, congelada antes de `B`). |
| Línea base | Buy-and-hold de la ventana, primera apertura → último cierre (como está implementado, `window_evaluation.py:103-116`). |
| Sin cambios | Mínimos 100 / 30 / 30 (DEC-005 Q8); PF ≥ 1.3; expectancy ≥ 0.10 R; DD ≤ 20%; Sharpe OOS ≥ 0.8; IC bootstrap 95% del expectancy OOS > 0 (DEC-005 Q9–Q11; `acceptance.py:50-51`). |

## No se fija ahora

Longitudes numéricas de `L_oos`, `L_lb` y la frontera `B` (dependen de `r`, después del piloto); comprobación de mínimos de orden reales. **Requerirían CR o decisión adicional:** Sharpe por calendario (marcado a mercado diario), límite de permanencia o regla de salida adicional (sumaría a `N_pre`), línea base neta de costes en el confirmatorio.

## Efecto

**D6 RESUELTA** para el piloto TF H4 y el confirmatorio que use su `r`. Quedan para congelar el piloto: confirmar las fórmulas derivadas (inicialización EMA, stop inicial, actualización del trailing), riesgo 1.5% y máximo 8/mes de RISK_POLICY y el esquema del contenido de configuración; autorización de FEAT-020; autorización expresa de congelación.

## No autoriza

Congelar, generar `config_sha256` definitivos, crear EXP-0002, implementar FEAT-020, ejecutar backtests, Walk-Forward, OOS, LOCKBOX o evaluaciones, fijar `B`, gasto de IA, Live, cambios de contrato, gates, `implementation/`, `feature_list.json` o estados de FEAT, commit ni push.
