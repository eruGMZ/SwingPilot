# DEC-031 — Confirmaciones del piloto TF H4 y autorización de FEAT-020 (estrategia RESEARCH)

**Fecha:** 2026-12-03
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** respuesta del propietario en sesión (2026-12-03): «Approve both» a la decisión única presentada por el Orquestador (confirmaciones pendientes del borrador WP-1 y autorización de FEAT-020).
**Línea base:** `932b77e`; contrato v1.14; DEC-029; DEC-030. **No modifica el contrato.**

## 1. Confirmaciones (borrador WP-1 §3 y §6)

| N.º | Elemento | Confirmado |
|---|---|---|
| P04 | EMA200 | Exponencial, α = 2/201, inicializada con la media simple de las primeras 200 velas H4 válidas. |
| P09 | Stop inicial | `open[t+1] − k × ATR14[t]`; puede ejecutarse en la propia vela de entrada. |
| P10 | Trailing | Al cierre de cada vela: `nuevo = max(stop_vigente, close − k × ATR14)`; vigente desde la vela siguiente; solo sube. |
| P24 | Riesgo por operación | 1.5% del equity (RISK_POLICY). |
| P25 | Frecuencia | Máximo 8 operaciones por mes calendario UTC, contadas por fecha de apertura; una posición a la vez (RISK_POLICY; REQ-G-004). |
| §6 | Esquema de contenido de configuración | `{config_id, entry{ema_period, adx_period, adx_threshold, adx_comparison "gt", fill "next_bar_open"}, exit{atr_period, atr_multiplier, stop "trailing_ratchet_close", signal_reversal_exit false}, signal_timeframe "H4", strategy_family "TREND_FOLLOWING", warmup_bars 200}`. |

`k` = múltiplo ATR de la configuración (A 2.0, B 2.0, C 1.5, D 3.0).

## 2. Autorización de FEAT-020 (solo AC-020-8)

**AUTORIZADA** la implementación de la estrategia Trend Following H4 como estrategia **RESEARCH**, usable en backtest y **no elegible en Paper/Live**, con los parámetros de DEC-029, DEC-030 y el punto 1. Se cumplen las condiciones de DEC-018 decisión 4 (D1, D3 e I2; AC-017-10), por lo que la restricción documental «no se define en ningún módulo hasta que se preregistre» (`src/swingpilot/engines/strategy.py`) queda superada por esta decisión para el piloto TF H4.

- **Alcance:** código en `src/` (usa `research/indicators.py`); lógica utilizable por `run_backtest`; regla de huecos de DEC-029 (`gap_affected`, sin imputación); pruebas con **datos sintéticos** (truncado/look-ahead AC-017-7, cada regla, huecos, no elegibilidad en Paper/Live).
- **Proceso:** implementa la sesión «Sonnet implementer»; revisión del Orquestador; QA independiente de la sesión «Opus decision manager»; aceptación del propietario.
- Si la regla de huecos o la marca `gap_affected` exigen cambiar `backtest.py` (FEAT-017), el cambio no está autorizado aquí: se detiene y se informa.

## No autoriza

Leer datos reales de SNAP-0001, crear EXP-0002, congelar el preregistro, generar `config_sha256` definitivos, ejecutar backtests reales (WP-2), Walk-Forward, OOS, LOCKBOX, cambios en `feature_list.json`, gates, contrato o estados de FEAT, gasto de IA, Paper, Live, commit ni push.

## Anexo — Bloqueo del stop inicial y aclaraciones de implementación (2026-12-03)

El implementador detuvo FEAT-020 antes de escribir código: `run_backtest` solo acepta un stop absoluto (`EntrySignal.stop_price`, `backtest.py:58-60`) decidido al cierre de `t` y comprobado ya en la vela de entrada, por lo que P09 (`open[t+1] − k·ATR14[t]`) no es representable sin look-ahead. Comprobado por el Orquestador.

| N.º | Elemento | Decisión |
|---|---|---|
| 3 | Stop inicial (propietario) | **Opción (a) AUTORIZADA:** cambio acotado de FEAT-017 en `src/swingpilot/research/backtest.py`: `EntrySignal` admite, de forma alternativa y exclusiva a `stop_price`, una distancia de stop que se resuelve contra el `open` real de la vela de entrada (referencia sin slippage). Retrocompatible; validación fail-closed (exactamente uno de los dos; distancia finita > 0); pruebas y QA independiente. P09 no cambia. |
| 4 | `gap_affected` (Orquestador) | Se deriva fuera de `backtest.py`: una operación es `gap_affected` si existe alguna vela NaN en `(entry_time, exit_time]`. Sin campo nuevo en `Trade`. |
| 5 | Límite de 8 al mes (Orquestador) | Cuenta **entradas ejecutadas**, fechadas por el `open_time` de la vela de entrada. La lógica lo deriva de velas visibles: una señal emitida en `j` se ejecutó si la vela `j+1` es válida y el stop resuelto queda por debajo del precio de ejecución. Sin look-ahead. |
| 6 | Reinicio del calentamiento (Orquestador) | Los indicadores se calculan sobre el **tramo contiguo de velas válidas** desde el último hueco (no se arrastra la recursión de EMA/Wilder a través de NaN). Sin entradas hasta 200 velas válidas en el tramo. Con posición abierta, el stop se mantiene y el trailing no se actualiza hasta que ATR14 esté disponible en el tramo. |

Los puntos 4–6 son interpretaciones de reglas ya aprobadas (DEC-029, DEC-031 §1), sin cambio de parámetros. Siguen sin autorizarse los elementos de «No autoriza».

## Anexo — Resultado y aceptación de FEAT-020 (2026-12-03)

- **Implementación:** «Sonnet implementer»: `src/swingpilot/research/tf_h4.py` (lógica `StrategyLogic`, estrategia `StrategyDefinition` RESEARCH, configuraciones A–D, `gap_affected`, `run_tf_h4`), `backtest.py` (`EntrySignal.stop_distance`, anexo p.3), docstring de `engines/strategy.py`, `tests/unit/test_feat020_tf_h4.py`. Orquestador: guarda de seguridad DEC-018 acotada a `research/tf_h4.py` con invariante RESEARCH (`tests/security/test_impl3_isolation.py`); correcciones O1 (reinicio de estado por ejecución) y O2 (rejilla H4 regular, fail-closed); **defecto P04 corregido** (`indicators.ema` siembra con el primer valor; ahora `tf_h4.ema_sma_seed`, media simple de las 200 primeras); pruebas de referencia EMA, ATR y ADX.
- **QA independiente («Opus decision manager»):** ronda 1 CONFORME CON OBSERVACIONES; ronda 2 (delta) CONFORME CON OBSERVACIONES, reconociendo que la ronda 1 no detectó el defecto P04.
- **Evidencia:** `pytest tests/unit tests/security` → 1939 passed; validadores exit 0; mutaciones de reglas clave detectadas (12/12 del implementador; reinicio O1, rejilla O2 y mes de entrada del Orquestador).
- **Decisión del propietario (2026-12-03):** **FEAT-020 (AC-020-8) y el cambio `stop_distance` ACEPTADOS.** Convención de siembra de Wilder para ATR y ADX (P05, P07): **recursión α = 1/14 sembrada con el primer valor, local al tramo** (`indicators.atr` / `indicators.adx`); se declara al congelar (residuo frente a la siembra por media simple tras 200 velas: ~1e-6 ATR, ~1e-5 ADX). Commit autorizado en `develop`, sin push.
- **Pendiente para la congelación:** confirmar `strategy_id` `TF_H4_<A–D>` y versión `0.1.0`; observaciones no bloqueantes: prueba del `_frame` del motor con fila ausente intermedia; coste O(n²) del recálculo por tramo; el límite mensual no se aplica en la `StrategyDefinition` del motor (RESEARCH excluida de Paper/Live; corresponde al Risk Manager en IMPL-4).
- `feature_list.json` y los estados de FEAT no cambian en esta decisión.
