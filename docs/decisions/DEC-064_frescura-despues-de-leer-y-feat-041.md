# DEC-064 — Frescura evaluada después de leer; corrida de humo (FEAT-041)

**Fecha:** 2026-12-09
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** plan aprobado en DEC-055; decisiones técnicas del Lead.
**Línea base:** `c376641`. **No modifica el contrato ni ningún umbral.**

## Contexto

Los llamadores tomaban `now` antes de leer y las fuentes fechan el dato después, así que con un reloj real `0 <= antigüedad <= máximo` fallaba: la compuerta de riesgo no aprobaba, no había entradas, los filtros no se persistían y los stops, OCO y ventas a mercado se habrían rechazado (Fail-Closed, sin exposición). Las pruebas usaban relojes fijos.

## Decisión

1. `read_price`, `read_fx`, `read_filters` y `_check_account` evalúan la hora **después** de leer. Los límites y las cotas no cambian y no hay tolerancia.
2. Los lectores aceptan un reloj o un `datetime`. Las marcas de decisión y de emisión siguen usando el `now` previo (más estricto).
3. FEAT-041: la herramienta de humo no envía órdenes simuladas (AC-041-1 no las exige) y escribe solo dentro de `--out-dir`.

## Revisión y evidencia

- QA Opus: sin GAP-CODE.
- Suite completa en Laptop B: 3008 passed, 7 skipped, 0 failed.

## Obligaciones

1. Las evidencias de ciclo completo de IMPL-5 usaban reloj fijo: revisar la clasificación de G4 en el cierre de WP-9a.
2. Los lectores aceptan un `datetime` fijo: evaluar exigir reloj en producción.
3. La vigencia se comprueba antes de leer la cuenta (`execution/engine.py`, preexistente).
4. `urllib` sigue redirecciones sin pasar por la guarda (corrida de humo y medición de frecuencia).
5. La frescura de los filtros es trivial (el exchange no entrega marca de tiempo).

## Aplicación

`feature_list.json` v1.54.0, `session-handoff.md`, `progress.md`.
