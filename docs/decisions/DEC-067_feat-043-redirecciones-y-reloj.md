# DEC-067 — FEAT-043: sin redirecciones HTTP y reloj invocable

**Fecha:** 2026-12-10
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** autorización del propietario (opción «Authorize») a la pregunta del Lead.
**Línea base:** `fcb6c08`. **No modifica el contrato ni ningún umbral.**

## Contexto

DEC-066 fijó como condiciones de entrada de G5, entre otras, rechazar toda redirección HTTP en los dos transportes (Binance público y Telegram) y que `build_paper_runtime` rechace un reloj no invocable. `urllib` seguía redirecciones.

## Decisión

1. FEAT-043 cubre las condiciones 1 y 2 de G5.
2. Un único opener sin redirecciones (`src/swingpilot/http_no_redirect.py`) para los dos transportes.
3. El cliente del SDK de Anthropic queda fuera de FEAT-043 (DEC-066 nombra dos transportes y el LLM no está autorizado). Parámetro técnico del Lead, a propuesta de QA: al autorizar el LLM: el cliente del SDK de Anthropic (httpx, follow_redirects=True) rechaza redirecciones o se justifica lo contrario (DEC-067).
4. El propietario confirma que hizo el push de `fcb6c08` a `origin/develop`; la nota «sin push» de `session-handoff.md` quedó desactualizada. La regla de no push para los agentes sigue vigente.

## Alternativas descartadas

- Autorizar solo las redirecciones: dejaba abierta la condición 2.
- No registrar la obligación del SDK: se perdería.

## Revisión y evidencia

- QA Opus: CONFORME, 0 GAP-CODE.
- Suite completa en Laptop B: 3044 passed, 12 skipped, 0 failed (41:37).

## Aplicación

`feature_list.json` v1.58.0, `session-handoff.md`, `progress.md`, `harness/plans/IMPL-5_plan.md`.
