# DEC-044 — Respuestas del propietario al plan de IMPL-5 (Q58–Q66)

**Fecha:** 2026-12-08
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** respuestas del propietario en sesión (2026-12-08) a Q58–Q66 de `harness/plans/IMPL-5_plan.md` rev. 2: todas las recomendaciones.
**Línea base:** `cb18b43`; contrato v1.14; DEC-017, DEC-038, DEC-043. **No modifica el contrato.**

## Contexto

El contrato no define el modelo de ejecución simulada ni varios canales y parámetros que el Execution Engine de Paper necesita.

## Decisión

| Q | Decisión |
|---|---|
| Q58 | **A.** El contrato no cambia: Paper solo admite estrategias `APPROVED`. El ciclo completo se prueba en la suite con una estrategia de fixture no seleccionable en ningún `run_mode`. En operación continua, sin estrategia aprobada: `NO_SETUP` / `NO_APPROVED_STRATEGY` / `NONE_APPROVED`, sin órdenes. |
| Q59 | **A.** Precio público actual con slippage adverso de 0.10 % (REQ-G-P04) y comisión; stop y take-profit como en REQ-G-109 (precio del nivel, o la apertura si hubo hueco; si se tocan ambos, primero el stop). |
| Q60 | **A.** Relleno completo en operación; las ejecuciones parciales se inyectan solo en pruebas. |
| Q61 | **A.** Entrada a mercado, tras comprobar al enviar la tolerancia de 0.5 % y la zona de entrada. El propietario acepta que el relleno puede exceder el límite autorizado por el slippage. |
| Q62 | **A.** Al arrancar se revisan las velas de 1 min desde la última observación; si el stop se tocó, se rellena como lo haría el exchange. TC-STOP-003 queda SINTÉTICO hasta IMPL-6. |
| Q63 | **A.** Fiscal Ledger de Paper en archivo separado, mismo DDL y motor, `exchange = 'PAPER'`, tipo de cambio de Binance marcado como no fiscal; BCI diferido. El `trades.db` real nunca recibe operaciones simuladas. Interpretación para Paper de REQ-G-038 y REQ-G-113. |
| Q64 | **B.** En IMPL-5: proceso continuo, reinicio automático y emisor del latido. El despliegue en Laptop B y la elección del servicio de vigilancia se difieren a antes de G7. REQ-G-036 se aplica solo con clave de Binance (IMPL-6). |
| Q65 | **A.** Velas públicas de 1 min (REST), al menos cada 60 s y en cada reconciliación. |
| Q66 | **A.** Salida manual por comando de Telegram, con verificación de identidad y confirmación, probado con transporte falso. |

## Alternativas descartadas

- CR para operar estrategias `RESEARCH` en Paper, o aprobar una estrategia antes de IMPL-5.
- Relleno al precio exacto; parciales aleatorios o por libro; entrada limitada; evaluación solo con el precio actual al arrancar.
- Registrar operaciones simuladas en `trades.db`; integrar el BCI en IMPL-5.
- Desplegar todo en IMPL-5 o diferir toda la operación continua; WebSocket o velas H4 para observar el precio; salida manual por CLI o ausente.

## Consecuencia registrada

Sin estrategia `APPROVED`, Paper no mide desempeño (REQ-G-082) y G7 liberaría infraestructura, no una estrategia validada.

## Aplicación

`harness/plans/IMPL-5_plan.md` rev. 3. No aprueba el registro de FEAT ni autoriza código, Paper, Telegram real, corridas LLM, Binance privado, órdenes, Live ni push.
