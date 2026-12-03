# DEC-029 — WP-1: parametrización del piloto TF H4 y autorización de D5 y D7

**Fecha:** 2026-12-02
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** mensajes del propietario en sesión (2026-12-02): «EXPLICIT AUTHORIZATION — WP-1: TF H4 PRE-REGISTRATION» (tabla de parametrización aprobada) y «Prefer approve the recommended options and authorize D5 and D7».
**Línea base:** `0f26fe3`; contrato v1.14; CONF-010 RESOLVED (DEC-028). Esta decisión **no modifica el contrato** ni requiere CR.
**Documento de trabajo:** `harness/plans/WP-1_TF_H4_preregistro_borrador.md` (borrador no congelado).

## Decisión

| N.º | Elemento | Decisión |
|---|---|---|
| 1 | Parametrización del piloto | **APROBADA** la tabla de §«Autorización de parametrización recibida» del documento de trabajo: Trend Following H4, BTC/USDT spot long-only; `close H4 > EMA200`; ADX Wilder 14 con umbral por configuración; ATR Wilder 14; entrada al `open` de la vela H4 siguiente a la señal; salida solo por trailing stop ATR que solo sube; cierre administrativo al fin de Train; sin D1 ni H1; solo velas H4 cerradas; NaN explícitos sin interpolación; comisión `max(real, 0.10%)` por lado; slippage 0.10% adverso; calentamiento de 200 velas H4 válidas; solo Train de SNAP-0001 (`open_time < 2024-03-15T00:00Z`); exploratorio, no confirmatorio; estado final permitido REJECTED o INCONCLUSIVE; **APPROVED prohibido**. |
| 2 | Configuraciones | **A (primaria)** ADX 25 / 2.0×ATR; **B** ADX 20 / 2.0×; **C** ADX 25 / 1.5×; **D** ADX 25 / 3.0×. Antecedentes 8 pares; piloto 4 pares; `N_pre` esperado **12**. |
| 3 | Opciones recomendadas del borrador | **APROBADAS:** CFG-1 (A–D), ATR-1 (ATR14), EXIT-1 (solo trailing + `end_of_data`), D1-0 (sin D1), H1-0 (sin H1), GAP-2 con la redacción del propietario (sin posición: reinicio del calentamiento de 200 velas válidas consecutivas; con posición: se mantiene el stop vigente, se aplica solo si la primera vela válida posterior alcanza el precio de salida, la operación se marca `gap_affected`, sin precios ni velas inventados, resultados con y sin operaciones afectadas). |
| 4 | FX | El tipo de cambio histórico MXN/USDT y USDT/MXN queda **excluido** del preregistro, del diseño de la estrategia y del backtest histórico. El piloto mide resultados y riesgo directamente en USDT. No se introduce un segundo par. FX en tiempo real para Paper/Live: **diferido** a una fase de implementación posterior. |
| 5 | P6 | **Obligatorio** antes de validar rendimiento: documentar cuánto afecta la incertidumbre de las ranuras NaN a posiciones, stops, objetivos y estimaciones de resultado. |
| 6 | **D5** (CR-023 §C.3.7) | **AUTORIZADA:** el piloto de tasa TF H4 es el primer experimento exploratorio nativo de la secuencia de CR-023 (I3), solo Train, previo a cualquier preregistro confirmatorio; su tasa `r` (por configuración y agregada) será la `trade_rate_source` del confirmatorio posterior. Autoriza la decisión de uso y orden, **no la ejecución**. |
| 7 | **D7** (CR-023 §C.5) | **AUTORIZADA:** la configuración del piloto es la de los puntos 1–3. |
| 8 | Pendientes (sin suposiciones) | `label_horizon_months`; número mínimo de operaciones; umbral exacto de suficiencia de muestra; definición precisa del Sharpe; pruebas estadísticas; línea base ingenua; parámetros del bootstrap; capital inicial simulado en USDT; **D6**. Permanecen PENDIENTES; la congelación exige resolverlos. |

## No autoriza

Congelar el preregistro, generar los `config_sha256` definitivos, crear EXP-0002, implementar FEAT-020, ejecutar backtests, Walk-Forward, OOS, LOCKBOX o evaluaciones reales, preregistro confirmatorio, D6, FX o pares adicionales, tipos de cambio históricos variables, gasto de IA, Live, órdenes reales, credenciales privadas, cambios de contrato, gates, `implementation/`, `feature_list.json` o estados de FEAT, commit ni push.
