# WP-2 — Backtest de Train del piloto TF H4 (EXP-0002): resultados e informe P6

**Fecha:** 2026-12-03 · **Autoridad:** DEC-033 · **Preregistro:** `20e6be1881ec7372b285e4f4c38364aad928045bb67e2bbc73d83f5b70daee9c` (commit `e11e8af`) · **Código de la estrategia/backtest:** `src/` en `e766e7d` (sin cambios hasta `e11e8af`; las métricas recalculadas dependen de `tf_h4.py` y `backtest.py` en ese commit)
**Reproducción (sin escrituras en el registro):** `.venv/bin/python harness/verification/WP-2_EXP-0002_backtest_train.py --metrics-only` · **Datos completos:** `WP-2_EXP-0002_resultados.json`, regenerado íntegro en una sola ejecución `--metrics-only` (sin retoques manuales). Incluye el detalle por operación.
**Revisión 2 (QA NO CONFORME → corrección):** F1 (calentamiento consecutivo), O1 (regeneración íntegra), O2 (doble cuota de R), O3 (línea base sobre Train completo). QA delta CONFORME CON OBSERVACIONES; O-a (comprobaciones con `raise` explícito, válidas con `python -O`) y O-b (commit de `src/`) atendidas por el Orquestador.
**Estado del experimento:** `REJECTED` (DEC-034: P6 aprobada por el propietario; A ≥ 30 operaciones). El estado terminal lo aplicó el Orquestador tras la QA independiente (DEC-033 §3).

## 1. Alcance y vinculación

- Datos: SNAP-0001, `kline_4h`, solo Train (`open_time < 2024-03-15T00:00Z`). El cargador de desarrollo trunca a `cuts_ms.train_end` para `TRADE_RATE_PILOT`; el script comprueba además `max(open_time) < train_end`. `verify_snapshot` exit 0 (`train_val` `f06edf64…9c86`).
- **Ventana efectiva (F1):** el calentamiento exige 200 velas H4 válidas **consecutivas** (P18). Se calcula con `tf_h4._segment_start`, la misma regla que usa la estrategia. Por la vela NaN de 2017-09-06T16:00Z, el tramo se completa al cierre de 2017-10-10T00:00Z y la ventana va de **2017-10-10T04:00Z** a 2024-03-15T00:00Z = **77.14 meses** (78 meses de calendario). La versión anterior contaba la 200.ª vela válida no consecutiva (77.81 meses). El script comprueba que ninguna entrada es anterior al inicio efectivo. 14411 velas H4, 37 NaN (21 huecos).
- Ruta O3/O4 (ejecución original del 2026-12-03, `--evaluate`): `FrozenPreregistration.begin_evaluation` por A–D con el contenido congelado, el `execution_model` congelado (0.001/0.001) y el dict `costs` congelado. Registro, líneas 8–17: PREREGISTERED → DATA_VALIDATION → DEVELOPMENT (`snapshot_verified`) y `CONFIGURATION_EVALUATED` + `EVALUATION_PERSISTED` para A–D (`E` = 4). Append-only: `--evaluate` se niega si ya constan evaluaciones.
- `--metrics-only` (revisión 2) no escribe en el registro. Valida, para A–D:
  - un único `CONFIGURATION_EVALUATED` ligado al SHA del preregistro y certificado por `EVALUATION_PERSISTED` (SHA-256 de la línea);
  - `evaluation_evidence_error` sin motivo;
  - `config_sha256` = SHA-256 de `canonical_json` del contenido congelado;
  - la vinculación O3/O4 de contenido, `execution_model` y `costs` (sin E/S).

  Los registros no almacenan `config_sha256` ni `costs`: se ligan por el SHA del preregistro. SHA-256 del registro antes y después: `772669fb…88ae`, sin cambios. El cargador anota sus lecturas en `var/access_logs/EXP-0002_WP-2.jsonl` (auditoría de accesos, fuera de Git).
- Sin Validation, OOS, LOCKBOX, Walk-Forward, configuraciones nuevas ni cambios de reglas.

## 2. Tasa de operaciones `r` (op./mes por fecha de apertura)

| Config. | Operaciones | `r` | IC 95% Garwood | Dispersión | IC 95% bootstrap por bloques |
|---|---:|---:|---|---:|---|
| A (primaria) | 243 | 3.15 | 2.77 – 3.57 | 1.91 | 2.45 – 3.68 |
| B | 296 | 3.84 | 3.41 – 4.30 | 1.86 | 3.05 – 4.41 |
| C | 318 | 4.12 | 3.68 – 4.60 | 2.18 | 3.27 – 4.79 |
| D | 153 | 1.98 | 1.68 – 2.32 | 1.34 | — (≤ 1.5) |
| Agregado (por configuración) | 1010 | 3.27 | 3.07 – 3.48 | | |

Bootstrap: bloques móviles de 3 meses de calendario, 10000 remuestreos, semilla 20261202; IC percentil. Indicador de viabilidad `r ≥ 0.91`: se cumple en A–D. A tiene ≥ 30 operaciones cerradas.

`r` por año (A): 2017 8.45 · 2018 1.33 · 2019 2.92 · 2020 3.83 · 2021 1.58 · 2022 2.84 · 2023 4.59 · 2024 6.17. 2017 (desde 2017-10-10) y 2024 son años parciales. Todas las configuraciones en el JSON.

## 3. Métricas descriptivas (no acreditan rendimiento sin P6; no se comparan con AC-017-8)

| Config. | PF | Expectancy (R) | R neto | DD máx. (1.5%) | Sharpe (`12·r_A` = 37.80) | Permanencia mediana (días) | Máx. (días) | > 2 meses |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| A | 1.47 | 0.216 | 52.4 | 23.7% | 0.65 | 2.0 | 17.2 | 0 |
| B | 1.48 | 0.222 | 65.6 | 21.1% | 0.64 | 2.2 | 17.5 | 0 |
| C | 1.22 | 0.112 | 35.7 | 31.8% | 0.38 | 1.3 | 8.2 | 0 |
| D | 1.88 | 0.379 | 58.0 | 14.0% | 1.02 | 4.5 | 23.7 | 0 |

Todas las salidas son `STOP`: ninguna `END_OF_DATA`. Señales omitidas por vela NaN: A 1, B 1; inválidas: 0.

**Línea base buy-and-hold (O3):** Train completo de SNAP-0001 («mismo Train», `statistical_tests.naive_baseline`), desde la apertura de 2017-08-17T04:00Z hasta el cierre de 2024-03-14T20:00Z. 4261.48 → 71388.94: **+1569% neto** de un viaje de ida y vuelta (bruto +1575%). Solo informativa.

## 4. Informe P6 (DEC-030 A)

| Config. | NaN que solapan posiciones | `gap_affected` | % de operaciones | % de \|R\| | % de R neto | `r` con / sin | PF con / sin | Expectancy con / sin | Reinicios de calentamiento | Huecos con posición |
|---|---:|---:|---:|---:|---:|---|---|---|---:|---:|
| A | 9 | 6 | 2.5% | 2.9% | 9.9% | 3.15 / 3.07 | 1.47 / 1.43 | 0.216 / 0.199 | 15 | 6 |
| B | 10 | 7 | 2.4% | 3.3% | 12.5% | 3.84 / 3.75 | 1.48 / 1.43 | 0.222 / 0.199 | 14 | 7 |
| C | 9 | 6 | 1.9% | 2.6% | 20.9% | 4.12 / 4.05 | 1.22 / 1.18 | 0.112 / 0.091 | 15 | 6 |
| D | 13 | 9 | 5.9% | 8.7% | 23.9% | 1.98 / 1.87 | 1.88 / 1.68 | 0.379 / 0.307 | 12 | 9 |

**Cuota de R (O2), en dos formas:**
- «% de \|R\|» = Σ\|R neto\| de las afectadas / Σ\|R neto\| de todas: mide su peso en la actividad.
- «% de R neto» = Σ R neto de las afectadas / R neto total: mide cuánto del resultado neto aportan.

La segunda es mucho mayor porque las afectadas son, en neto, ganadoras: parte relevante del resultado neto (≈ 10–24%) depende de operaciones con incertidumbre de huecos. La revisión 1 solo informaba la primera.

**Horquilla de salida por operación afectada** (JSON: `p6.affected_trade_exit_ranges`): para cada hueco dentro de la posición, el R neto si la salida hubiera ocurrido (a) al stop vigente o (b) al `open` de la siguiente vela válida. En ninguna operación afectada se tocó el stop en la primera vela válida tras el hueco: todas continuaron y salieron más tarde por `STOP`. La incertidumbre es si el recorrido no observado del hueco alcanzó el stop. Casos de mayor amplitud: A/C/D 2020-04-24 (real +4.43 / +6.29 / +2.55 R frente a −0.75 / −0.68 / −0.81 R si el hueco hubiera tocado el stop) y D 2020-12-09 (+7.66 frente a +4.24 R).

**Conteos de huecos:** «Reinicios de calentamiento» = huecos sin posición abierta (calentamiento de 200 velas consecutivas reiniciado). «Huecos con posición» = huecos durante una posición: el stop se mantiene y el ATR del trailing se reinicia con el tramo nuevo.

## 5. Pendiente (fuera del alcance del implementador)

- Aprobación de P6 por el propietario y QA independiente. Después, estado terminal según DEC-030 A: A tiene 243 ≥ 30 operaciones, así que REJECTED si P6 se aprueba e INCONCLUSIVE si no. Lo aplica el Orquestador.
- Walk-Forward de FEAT-017: pendiente separado (DEC-033 §2).
