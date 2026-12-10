# DEC-069 — Aprobación del plan de entrada a G5 (FEAT-044)

**Fecha:** 2026-12-10
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** respuestas del propietario a las preguntas del Lead sobre P1-P4 de `harness/plans/G5_entrada_plan.md`, la condición 4 de DEC-066 y la aprobación de la posición de prueba.
**Línea base:** `cfeb1c8`

## Contexto
DEC-068 propuso el plan sin autorizar implementación ni red. La suite de FEAT-043 informó 3044 passed, 12 skipped (log en Laptop B).

## Decisión
1. **P1:** corrida continua de 6 horas en Laptop B, con un reinicio controlado.
2. **P2:** se autorizan GET públicos de solo lectura para FEAT-044 y su corrida. Telegram solo local. Sin credenciales, Binance privado, órdenes reales, LLM real, bot real, Live ni dependencias nuevas.
3. **P3:** se aprueba inyectar un `TRADE_PROPOSAL` en `production.process_proposal`. Risk Manager y puerta de ejecución intactos; sin alterar límites ni stops.
4. **Aprobación de la propuesta de prueba:** la simula el lanzador como propietario ficticio a través del Telegram local; se verifican propietario, estado y vigencia. Se informa como simulada, nunca como aprobación del propietario real.
5. **P4:** `paper run` se corrige en FEAT-044 para inicializar la cuenta simulada.
6. **Condición 4 de DEC-066:** TC-RM-10 y bloqueo mensual del 5 % se declaran no obtenibles con fuente real antes de v1 (se conserva la evidencia sintética; no se generan pérdidas artificiales). Recuperación: reinicio controlado de la corrida; sin posición abierta se declara parcial. Stops: se intentan sobre la posición de prueba; si no se disparan o el flujo no lo permite, se declaran no obtenibles antes de v1.

## Alternativas descartadas
Corrida de 24 h; no autorizar red; sin posición de prueba; aprobación manual en B; cuenta inicializada solo en el lanzador; decidir la condición 4 tras la corrida; exigir evidencia real.

## Aplicación
Registrar FEAT-044; ciclo Sonnet, revisión Opus de solo lectura, una ronda de corrección, suite completa en B, registro y commit sin push. La corrida se clasifica SINTÉTICO. G5, G6 y G7 siguen PENDING.
