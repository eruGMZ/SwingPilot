# DEC-066 — Cierre de WP-9a, G4 y nota de estado del SOW

**Fecha:** 2026-12-10
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** QA independiente de cierre (`harness/verification/WP-9a_QA_cierre.md`) y respuestas del propietario en sesión (2026-12-10), las tres la recomendación; decisiones técnicas del Lead.
**Línea base:** `3f1ec2c`; DEC-052..065. **No modifica el contrato ni umbrales.**

## Decisión

**Del propietario**
1. **WP-9a se CIERRA** (FEAT-037..042 DONE). La operación de extremo a extremo **no se ha demostrado**: la corrida continua con fuentes públicas pasa a condición de entrada de G5 y el bot real sigue reservado a G7 bajo DEC específica.
2. **G4 se mantiene PASS CON OBSERVACIONES** (IMPL-1..5 y WP-9a), con observación explícita.
3. **SOW:** nota de estado fechada, sin cambiar alcance ni texto original.

**Técnicas del Lead (obligaciones de DEC-064)**
4. Redirecciones de `urllib`: se rechazan antes de G5.
5. Reloj fijo: los llamadores de producción pasan el reloj invocable; se añadirá el rechazo de un reloj no invocable antes de G5.
6. Frescura de filtros: limitación aceptada de la fuente (exchangeInfo no trae hora); sin cambio de código.
7. Vigencia comprobada antes de leer la cuenta: cerrada como mitigada, porque `consume_verdict` rechaza un veredicto vencido y la operación se invalida.

## Condiciones de entrada de G5

1. Rechazar toda redirección HTTP (3xx) en los dos transportes (Binance público y Telegram), con prueba.
2. `build_paper_runtime` rechaza un reloj no invocable.
3. Corrida continua del proceso Paper con fuentes públicas reales y Telegram local (E2E no demostrado en WP-9a).
4. Evidencia con fuente real, o decisión expresa sobre su imposibilidad, para TC-RM-10, el bloqueo del 5 %, el disparo de stops y la recuperación.

## Obligaciones que siguen abiertas

- **Antes de G7:** validación operativa de FEAT-039 en B (servicio, reinicio/linger, latido obsoleto o STOPPED, SIGTERM, DEGRADED repetido); aviso repetido en EXIT_PENDING (observado en código, no reproducido); smoke del bot real.
- **Al autorizar el LLM:** EvidenceProvider y decision_cycle en la CLI.
- **G6 o backlog:** OBS de DEC-057 y de FEAT-040.

## Alternativas descartadas

Mantener WP-9a abierto hasta la corrida continua; reabrir G4; redactar una versión nueva del SOW.
