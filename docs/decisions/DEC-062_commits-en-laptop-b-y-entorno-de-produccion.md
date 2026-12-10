# DEC-062 — Commits en Laptop B y entorno de producción

**Fecha:** 2026-12-09
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** respuestas del propietario en sesión (2026-12-09).
**Línea base:** `e3e72d3`; DEC-060, DEC-061. Enmienda DEC-061 (no hay sesión operadora) y la regla «Sonnet no hace commits» solo para Laptop B. No modifica el contrato.

## Decisión

1. En Laptop B no hay sesión operadora: el Lead dirige directamente las sesiones «production» por el buzón.
2. «Sonnet implementer production» ejecuta git, entorno y suite, y **puede hacer commits en B solo cuando el Lead lo indique**, con archivos nombrados, tras revisar el Lead el cambio, y **sin push**. Escribe los registros de Harness únicamente con el texto o las instrucciones del Lead.
3. Entorno de B: uv 0.13.13 en la cuenta de usuario, Python 3.14.4, `.venv` desde `requirements-dev.lock` con `--require-hashes` (autorizado por el propietario). Línea base de la suite en B: 2961 passed, 8 skipped, 0 failed (2519.74 s) sobre `e3e72d3`.

## Alternativas descartadas

Abrir una sesión operadora; que el propietario ejecute los comandos; usar el Python 3.12.3 del sistema.

## Aplicación

`session-handoff.md`, `progress.md`.
