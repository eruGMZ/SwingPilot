# DEC-054 — Decisiones de planificación de WP-9a (D1, D2, D4)

**Fecha:** 2026-12-09
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** respuestas del propietario en sesión (2026-12-09) a la propuesta del Lead sobre `harness/plans/WP-9a_plan.md` rev. 1.
**Línea base:** `4c844ef`; DEC-038 Q51/Q54, DEC-044 Q64=B, DEC-053. **No modifica el contrato.**

## Decisión

1. **D1:** una sola DEC acompañará la aprobación del plan y autorizará fuentes públicas de solo lectura (sin credenciales) para FEAT-040..042. **No surte efecto hasta la aprobación explícita del plan.**
2. **D2:** FEAT-039 se implementa en WP-9a con Laptop A (Ubuntu 26.04) como desarrollo y pruebas locales/simuladas, compatible con Laptop B (Linux Mint XFCE), sin dependencias del entorno gráfico y con requisitos, versiones y permisos documentados. Despliegue y validación en Laptop B se difieren a antes de G7 (Q64=B); no se requiere acceso a Laptop B en WP-9a.
3. **D4:** el bot y sus credenciales ya existen; deben permanecer protegidos y fuera del control de versiones. FEAT-042 usa un servidor HTTP local simulado y no invoca el bot real; el uso real se reserva para G7 bajo DEC específica. No autoriza trading ni modifica la autoridad del backend.
4. **D3** sigue pendiente hasta tener la medición.

## Alternativas descartadas

DEC por corrida (D1); diferir FEAT-039 entero o desplegar en Laptop B dentro de WP-9a (D2); bot real dentro de WP-9a (D4).

## Aplicación

`harness/plans/WP-9a_plan.md` rev. 2, `session-handoff.md`, `progress.md`.
