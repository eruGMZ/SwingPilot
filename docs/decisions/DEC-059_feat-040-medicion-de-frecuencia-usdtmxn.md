# DEC-059 — FEAT-040 Medición de frecuencia de USDTMXN (herramienta)

**Fecha:** 2026-12-09
**Propietario:** Erick Uriel Reyes Gómez (plan aprobado en DEC-055); decisiones técnicas del Lead.
**Origen:** FEAT-040 de `harness/plans/WP-9a_plan.md`; QA independiente («Opus decision manager», solo lectura, sin red): sin GAP-CODE en la primera revisión, pero con tres riesgos de interpretación (I1–I3); re-verificación focalizada: 2 GAP-CODE (lista de endpoints solo declarativa; la ruta fiscal no puede mostrar obsolescencia); dos rondas de corrección.
**Línea base:** `14286f8`; DEC-055. **No modifica el contrato ni ningún umbral.**

## Decisión (parámetros técnicos)

1. **Herramienta** `scripts/fx_frequency.py` + `market_data/fx_frequency.py` (versión 2.1.0, esquema `swingpilot.fx_frequency_report/3`). Solo lectura, apertura explícita con `--allow-network` (sin ella sale con 2 antes de construir nada); la prueba de red real solo con `SWINGPILOT_REAL_NETWORK_TESTS=1`.
2. **Dos rutas medidas por separado (I1, opción c):** ruta de la compuerta de riesgo (`fx_usdt_mxn()` por `/trades`, contra `RiskConfig.fx_max_age`) y ruta del libro fiscal (`fx_usdt_mxn_at` por velas, contra `MAX_AGE`). Se informan además `paper.market.MAX_AGE` (límite de `read_fx`) y si los límites difieren. Los límites son de solo lectura.
3. **Honestidad estadística:** los intervalos no cruzan muestras fallidas (huecos no observados, no atribuidos a la fuente); un tramo solo de «sin operaciones en los 5 min previos» se atribuye a la fuente (`source_stale_no_trades`, coincidencia estrecha con el texto fijado por una prueba); la antigüedad de la ruta fiscal se calcula respecto a la operación; en esa ruta la fracción obsoleta es 0 por construcción y la obsolescencia aparece solo como fallos.
4. **Seguridad de red:** el transporte solo admite GET `https` al host base y a `/time`, `/klines` y `/trades` (rechazo sin enviar ni contar); cuenta todo GET (reintentos incluidos) con tope duro (por defecto 800, máximo 2000); se detiene ante 429/418/403; sondeo 10–60 s (15 por defecto); duración ≤ 86400 s y muestras ≤ 1000; escribe solo `fx_frequency_<inicio>.json` en el directorio de salida, sin sobrescribir; informe parcial ante interrupción; salida 1 si alguna ruta no obtuvo muestras válidas.
5. **No decide:** el informe declara «NINGUNA… propietario (D3)»; si la frecuencia incumple los 5 min, la decisión es del propietario.
6. **Alternativas descartadas:** medir solo la ruta fiscal; solo la de `/trades`; cambiar producción para tipar el fallo de la ruta fiscal; lectura histórica de velas de varias horas (posible mejora futura).

## Aplicación

`src/swingpilot/market_data/fx_frequency.py`, `scripts/fx_frequency.py`, `tests/unit/test_fx_frequency.py`; `feature_list.json` v1.50.0. La corrida real (autorizada por DEC-055) es un paso posterior con su propia evidencia.
