# D4-PROFILE-EVIDENCE — Perfil de datos históricos de D4 (evidencia de desarrollo, NO vinculante)

**Fecha:** 2026-11-28 · **Línea base:** `7f1e311` · **Contrato:** v1.13 congelado · **Scope Freeze:** activo.
Este documento es evidencia de desarrollo. No modifica el contrato, no registra CR-026 ni crea DEC-027, y no autoriza implementación, descarga, snapshots, OOS, LOCKBOX ni D5–D7. D4-EXEC-R2 permanece BLOQUEADA.

## 1. Procedencia
- Fuente: salida capturada del perfilado de solo lectura (D4-DATA-PROFILE) en la transcripción de la sesión `21eed4f3-6cd5-41cf-ac64-3bedf1d8d90c` (`~/.claude/projects/-home-erick-Documentos-Projects-SwingPilot/21eed4f3-….jsonl`, resultado de herramienta en la línea 264 [corregido a 265; ver §6]), sobre la API pública de Binance (`data-api.binance.vision`), rango 2017-08-17 → 2026-10-31 (`D_dev` = 2026-11-01T00:00:00Z exclusivo), 106 peticiones públicas completadas (presupuesto 120), código de salida 0.
- Los scripts de esa sesión (`profile.py`, `candle_probe.py`) **no** se ejecutaron de nuevo; no hubo red ni nueva descarga. No se conservan valores OHLCV (el perfilado solo imprimió marcas de tiempo y desviaciones).
- «C3» = predicado estricto de consistencia de `close_time`: `deviation_ms = close_time_reportado − (open_time + intervalo − 1)`; C3 si ≠ 0 (`profile.py` líneas 27-28). Coincide con la comprobación de `Candle.__post_init__`.

## 2. Perfil verificado (aritmética comprobada)
| Intervalo | Slots esperados | Válidas | Exclusiones C3 | Huecos originales | Filas recibidas |
|---|---|---|---|---|---|
| 1d | 3363 | 3362 | 1 | 0 | 3363 |
| 4h | 20178 | 20140 | 21 | 17 | 20161 |
| 1h | 80712 | 80566 | 14 | 132 | 80580 |
| Total | 104253 | 104068 | 36 | 149 | — |

Comprobaciones: válidas + C3 + huecos = esperados en los tres intervalos; filas recibidas + huecos = esperados; sin duplicados ni filas fuera de orden; ninguna anomalía distinta de C3 (`production_reject_but_no_predicate=0`, `predicate_but_production_accept=0`). Las sondas sintéticas previas confirmaron que `Candle` acepta volumen NaN y `high` infinito (defecto separado, P7).

## 3. Lista permitida candidata (36 registros exactos) — COMPLETA
Archivo: `implementation/d4_profile_c3_allowlist_candidate.jsonl` (36 líneas, 6153 bytes). Registros recuperados literalmente de la salida capturada (`open_time` en UTC al segundo y `deviation_ms` exacto); `reported_close_time` y `expected_close_time` se derivan aritméticamente de esos dos valores y del intervalo (sin inferencia a partir de agregados). Conteo: 1d = 1, 4h = 21, 1h = 14. Todos: `open_time` alineado al intervalo, único por (`interval`,`open_time`), `deviation_ms` < 0 y `open_time ≤ reported_close_time < expected_close_time`.

**Especificación de serialización canónica:** un registro por línea con las claves `interval`, `open_time`, `reported_close_time`, `expected_close_time`, `deviation_ms`, `reason_code` (valor `C3_EARLY_CLOSE`); JSON con claves ordenadas alfabéticamente, separadores `(",", ":")`, solo ASCII, enteros decimales (sin flotantes); cada línea termina en `\n` (UTF-8). Orden determinista: (milisegundos del intervalo ascendente, `open_time` ascendente), es decir 1h, 4h, 1d.

| Ámbito | SHA-256 |
|---|---|
| **Los 36 registros (digest canónico)** | `0f251a400f1535ed483032d098865f4c937a5f0fa1d31d513482203de973c3dd` |
| 1h (14) | `d48f24d763d6df37ca69d6816ff12f4b48536170057e5692f8f58c16b999d56a` |
| 4h (21) | `a381e357e175893d148de746a2b1deec90a7fbef03769d8ccec61c5728d4dc0f` |
| 1d (1) | `72009e259af720d8154329a52b469ee2c7860162ac00e13a5a604832a92d7480` |

Verificación: `sha256sum implementation/d4_profile_c3_allowlist_candidate.jsonl`. Es una **candidata**: la lista permitida vinculante solo existirá si se aprueba y registra CR-026. Procedencia: salida capturada de una sola sesión, sin certificación independiente; una futura construcción real debe comparar el conjunto observado con la lista y abortar ante cualquier diferencia.

## 4. Resoluciones de diseño del propietario (aprobadas como diseño; NO implementadas)
| ID | Resolución |
|---|---|
| P1 = C | Exclusión histórica controlada y NaN de velas C3 elegibles. |
| P2 = D | Lista permitida exacta más topes por intervalo. |
| P3 = B | Evidencia en el manifiesto y digest ligado. |
| P4 = B | Contrato v1.14 y esquema de manifiesto 2.1.0 propuestos. |
| P5 = B | OOS y LOCKBOX permanecen estrictos. |
| P6 = C | Resolver la incertidumbre del backtest antes de la acreditación de rendimiento. |
| P7 = B | Corrección separada del defecto de valores no finitos bajo DEC-026 (D4-FINITE-FIX). |
| P8 = B | Reabrir FEAT-015 y revalidar FEAT-016 cuando se autorice. |

Estado: diseño aprobado únicamente. CR-026 no registrada, DEC-027 no creada, contrato v1.13 y esquema 2.0.0 vigentes, sin cambios de código, pruebas, FEAT ni gates.

## 5. Actualización de estado (CR026-CONTRACT, 2026-11-28)
CR-026 y DEC-027 quedan **registradas** y el contrato v1.14 / esquema de manifiesto 2.1.0 **especificados** (solo contractual; sin implementación). Las resoluciones P1–P8 constan en `harness/change_requests/CR-026_exclusion-controlada-c3-snapshot-desarrollo.md`. Este documento y la lista candidata no se modifican en su contenido original (SHA-256 de la lista sin cambios); las afirmaciones «CR-026 no registrada», «DEC-027 no creada» y «contrato v1.13 vigente» de las secciones anteriores quedan **superadas** (texto conservado). D4-EXEC-R2 sigue BLOQUEADA.

## 6. Corrección documental del localizador (CR026-CLOSE, 2026-11-28)
El localizador de procedencia de §1 indicaba la línea **264** de la transcripción de la sesión `21eed4f3-…`; el valor correcto es la línea **265**. Corrección puramente documental por autorización del propietario; el texto original se conserva marcado en §1. No se accedió a la transcripción ni se modificó. La lista candidata y sus SHA-256 (§3) no cambian.
