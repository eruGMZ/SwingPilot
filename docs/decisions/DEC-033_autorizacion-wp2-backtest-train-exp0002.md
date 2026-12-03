# DEC-033 — Autorización de WP-2: backtest de Train del piloto TF H4 (EXP-0002)

**Fecha:** 2026-12-03
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** respuesta del propietario en sesión (2026-12-03): «Authorize WP-2».
**Línea base:** `e11e8af`; contrato v1.14; DEC-029..032; preregistro EXP-0002 `20e6be1881ec7372b285e4f4c38364aad928045bb67e2bbc73d83f5b70daee9c`. **No modifica el contrato.**

## 1. Autorizado

Evaluación del piloto **conforme al preregistro congelado** de EXP-0002 (AC-017-11):

- Backtest de Train (SNAP-0001, `open_time < 2024-03-15T00:00Z`) de las configuraciones A–D con `run_tf_h4`, el `execution_model` congelado y exactamente el dict `costs` congelado (O3).
- Métricas del preregistro (`metrics`), pruebas de DEC-030 A (IC de Garwood, `r` por año, dispersión, bootstrap si procede; `n_resamples = 10000`, `seed = 20261202`, `block_size = 3`), línea base buy-and-hold e informe **P6** completo.
- Persistencia de la evaluación por la ruta vinculada a O3/O4 (WP-0) y transiciones de estado que el registro exija **hasta antes del estado terminal**.

## 2. Acotación respecto de la pregunta formulada

La pregunta del Orquestador mencionaba «Walk-Forward Train+Val». El preregistro congelado declara `period.validation_oos_lockbox = "no acceso"` y `wf_design.executed_in_pilot = false`; un preregistro congelado no se amplía. Por tanto **WP-2 no ejecuta Walk-Forward ni accede a Validation**. El Walk-Forward de FEAT-017 queda como pendiente separado del cierre de IMPL-3.

## 3. Estado terminal

El estado final (REJECTED o INCONCLUSIVE, DEC-030 A) depende de la aprobación de P6 por el propietario. El implementador entrega resultados e informe P6 **sin** aplicar el estado terminal; lo aplica el Orquestador tras la decisión del propietario y la QA independiente («Opus decision manager»).

## No autoriza

Validation, OOS, LOCKBOX, Walk-Forward, nuevas configuraciones o cambios de reglas (cuentan en `N_pre`), preregistro confirmatorio, gasto de IA, Paper, Live, cambios de contrato o gates, push.
