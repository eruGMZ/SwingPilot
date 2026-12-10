# IMPL-5 «Paper Trading» — Plan

**Estado:** APROBADO rev. 3 e inicio autorizado (DEC-045, 2026-12-08). FEAT-029..036 registradas en `feature_list.json`.
**Autorización de esta redacción:** DEC-043 (2026-12-08): solo planificación.
**Revisión independiente:** «Opus decision manager», 2026-12-08, solo lectura, sobre la rev. 1: **NO CONFORME** (B1–B3, O1–O12). La rev. 2 incorpora los hallazgos; sin nueva revisión.
**Fuente:** architecture.md §3.4, §4, §7 fila 5; requirements.md REQ-G-022, 027, 031, 032, 035–039, 075, 076, 082, 109 (modelo de ejecución, solo como referencia), 110–114, 132, P01–P05, P18–P20, P26; data_flow.md §1 (Fases 6–7) y §2; api_contracts.md §3.8 B (B.5, B.6), §6, §7.1; test_plan.md (TC-STOP, TC-REC, TC-FL, TC-AC); DEC-017 Q41, DEC-038..042; SOW v1 WP-8. Contrato vigente v1.14 (sin cambios).
**Criterio de salida (architecture.md §7, fila 5):** el ciclo completo se prueba sin comprometer capital real.

## 1. Principios de diseño (técnicos, conservadores)

1. **Frontera de exchange única.** El Execution Engine habla con una interfaz de exchange (enviar con identificador de cliente, consultar por identificador, cancelar, órdenes abiertas, saldos, ejecuciones). IMPL-5 entrega solo la implementación **simulada**, con estado durable. La implementación real es de IMPL-6.
2. **Sin credenciales ni órdenes reales.** PAPER usa únicamente `PAPER_LEDGER` y datos públicos de Binance; una prueba estática demuestra que no existe cliente privado ni ruta a él.
3. **Una sola función de envío**, que exige un veredicto consumido de la puerta (`ENTRY_PENDING`) o, para salidas y stops, una operación abierta; persistir antes de cada acción externa.
4. **Fail-Closed:** precio, tipo de cambio o filtros ausentes o vencidos → sin orden; las acciones de protección siguen disponibles según REQ-G-031 (nunca se cierra a ciegas).
5. **Un solo proceso mutador** de las bases de estado.
6. **Dos almacenes independientes.** El del exchange simulado representa a Binance y es independiente de `state.db`. El Execution Engine persiste en `state.db`, antes de cada acción externa, la intención de orden con su identificador de cliente determinista; para la entrada, en la misma transacción atómica que el consumo del veredicto hacia `ENTRY_PENDING`; `EXIT_PENDING` antes de toda venta, incluido el cierre protector. Las pruebas de recuperación simulan la caída entre ambos almacenes.
7. **Identificador de cliente** (parámetro técnico, cierra el PENDING de REQ-G-032): `sp-<hash(correlation_id)[:24]>-<secuencia>`, ≤ 36 caracteres; se verifica contra los límites de Binance en IMPL-6.
8. Los ganchos de prueba (estrategia `APPROVED` de fixture, inyección de parciales) no son seleccionables en ningún `run_mode` (guarda + prueba, como DEC-038 Q48 (2)).

## 2. Alcance propuesto (FEAT-029..036, en orden de ejecución)

| FEAT | Contenido | Requisitos / pruebas del contrato |
|---|---|---|
| FEAT-029 | **Exchange simulado y cuenta de Paper.** Órdenes, ejecuciones totales y parciales, saldos y comisiones durables; consulta por identificador de cliente; capital inicial 3,000 MXN convertido y auditado; comisión idéntica a la del sizing; `AccountStateProvider` con `account_source = PAPER_LEDGER` y antigüedad máxima del saldo de 5 min. Modelo de ejecución según Q59–Q60. | REQ-G-010, 012, 032 (3), 082, P03, P04; DEC-038 Q48–Q50 |
| FEAT-030 | **Fuentes públicas.** Observación del precio (Q65), tipo de cambio USDT/MXN (máx. 5 min) y filtros del instrumento; sin credenciales; ausente o vencido → Fail-Closed. | REQ-G-P01, P02, P05 |
| FEAT-031 | **Fiscal Ledger.** DDL, índices, vistas y FIFO; inserción solo tras ORDER_FILLED confirmado; destino y tipo de cambio de Paper según Q63; prohibiciones de REQ-G-059 sobre registros fiscales. | REQ-G-110..114, 059; api_contracts.md §7.1; TC-FL-001..005 |
| FEAT-032 | **Execution Engine: entrada.** Intención de orden y consumo del veredicto (principio 6); re-verificación en el consumo de vigencia, bloqueos, equity y presupuesto (bloqueante); tolerancia 0.5 %; redondeo exacto; `ENTRY_PENDING → ENTRY_FILLED / ENTRY_FAILED`; parciales como eventos independientes; cancelación de entradas pendientes. Tipo de orden según Q61. | REQ-G-022, 032, 037, 039, 042, 075, P20; TC-AC-09 (a–d), TC-AC-12 (a); TC-REC-001, 003 |
| FEAT-033 | **Stops y cierre protector.** Stop individual u OCO por la cantidad ejecutada; STOP_ORDER_PLACED / FAILED / REPLACED; solo endurecer; cierre protector. Las acciones de protección y las salidas están disponibles bajo todo bloqueo, incluido el modo seguro. | REQ-G-024, 027, 031; api_contracts.md B.6; TC-STOP-001..012 |
| FEAT-034 | **Salidas y resultado.** Stop ejecutado, señal de estrategia, take-profit e instrucción manual (Q66); PnL neto, racha de pérdidas; `on_equity_update` en cada cambio de equity; registro en el Fiscal Ledger. | REQ-G-020..025; api_contracts.md B.5; data_flow.md §2 |
| FEAT-035 | **Reconciliación y recuperación.** Recuperación por estado (REQ-G-038, todos, incluido `ENTRY_PENDING` consumido); regla provisional de CONF-013 (DEC-040 A1); reconciliación al arrancar, antes y después de cada ciclo y cada 5 min con posición; EXCHANGE_DESYNC según DEC-039; STARTUP_RECONCILIATION_COMPLETED; comportamiento con el proceso detenido según Q62. | REQ-G-032, 038, P19, P26; TC-REC-002, 004..009; TC-AC-12 (b, c) |
| FEAT-036 | **Cableado de producción y operación continua.** Punto de entrada y planificador; latido; Risk Analyst ligado por `authorization_id`; `regime_state` y causalidad; `EvidenceProvider` de producción; re-ejecución de las pruebas SINTÉTICO (TC-RM y FEAT-028) sin cambiar aserciones. Alcance de Laptop B según Q64. | REQ-G-035, 076, 132, P18; TC-AC-03, 05, 06, 10, 11, 13; TC-FLOW-002/003 |

Los criterios de aceptación definitivos (AC-0xx) se redactan al registrar las FEAT, tras las respuestas.

## 3. Obligaciones heredadas

| Origen | Obligación | FEAT |
|---|---|---|
| DEC-042, FEAT-026 O2/O3 | Re-verificar vigencia, bloqueos, equity y presupuesto al consumir el veredicto (**bloqueante**) | 032 |
| FEAT-026 O0, O1, O4 | Función de envío única con escaneo estático; consumo auditado con OPERATION_STATE_CHANGED; un solo proceso mutador | 032, 036 |
| FEAT-026 O5, O6 | Recuperación de `ENTRY_PENDING`; TC-AC-09 contra el motor real | 035, 032 |
| FEAT-023 | `run_mode` siempre con `audit_store` y fuente de cuenta; re-redondeo exacto de la cantidad autorizada; reconstrucción por `proposal_id` | 029, 032, 036 |
| FEAT-024, FEAT-028 | `on_equity_update` en cada cambio de equity y en el primer ciclo del mes; cancelar entradas pendientes | 034, 032 |
| DEC-042, FEAT-028 | Risk Analyst por `authorization_id`; causalidad; re-ejecución de SINTÉTICO | 036 |
| DEC-038 Q50 | El simulador cobra la comisión usada en el sizing | 029 |
| DEC-040 / CONF-013 | PROPOSED → INVALIDATED solo en la ruta de arranque, auditada | 035 |
| FEAT-007 | Fiscal Ledger | 031 |
| DEC-017 Q41 | Operación continua en Laptop B | 036 (Q64) |
| DEC-037 | `EvidenceProvider` de producción | 036 |

Las observaciones O3–O5 de FEAT-028 y O7–O8 de FEAT-026 quedan como riesgos documentados. O-D3-1 / O-D3-2 siguen como deuda: solo condicionan una corrida LLM real, fuera de este alcance.

## 4. Fuera de alcance

- Cliente privado de Binance, credenciales, permisos e IP de la clave (REQ-G-093) y verificación de IP pública (REQ-G-036): IMPL-6, porque en Paper no hay clave.
- Live; corridas LLM reales; bot real de Telegram. Cada uno exige su propia línea de DEC (DEC-038 Q51, Q54).
- Promoción de estrategias, OOS y LOCKBOX.
- Cambios de contrato, salvo que Q58 elija B.

## 5. Decisiones del propietario

**Resueltas (DEC-044, 2026-12-08):** Q64 = **B**; las demás = **A**. La tabla se conserva como registro de las opciones.

| Q | Pregunta | Opciones | Recomendación |
|---|---|---|---|
| Q58 | Qué opera Paper sin estrategia `APPROVED`. El contrato (api_contracts.md §3.8 B) solo admite candidatos `APPROVED` con elegibilidad confirmatoria vigente; sin ellos, `NO_SETUP` / `NO_APPROVED_STRATEGY` / `NONE_APPROVED`. DEC-017 Q43 y el SOW aceptan ese estado. | **A.** Contrato vigente: el ciclo completo se prueba en la suite con una estrategia de fixture no seleccionable en ningún `run_mode`; en operación continua no hay órdenes y Paper no mide desempeño (REQ-G-082). **B.** CR que cambia el contrato para admitir `RESEARCH` en Paper; debilita REQ-G-P23 / CR-023 / CR-025. **C.** Aprobar antes una estrategia (OOS y LOCKBOX prospectivos; meses). | **A** |
| Q59 | Precio de ejecución simulado (contrato silente). | **A.** Precio público actual con slippage adverso 0.10 % (REQ-G-P04) y comisión; stop y TP como en REQ-G-109 (precio del nivel, o la apertura si hubo hueco; si se tocan ambos, primero el stop). **B.** Precio exacto sin slippage. **C.** Modelo de backtest también en la entrada. | **A** |
| Q60 | Ejecuciones parciales simuladas (contrato silente). | **A.** Relleno completo en operación; parciales inyectados solo en pruebas. **B.** Aleatorios. **C.** Según profundidad del libro. | **A** |
| Q61 | Tipo de orden de entrada (contrato silente). | **A.** Mercado, tras comprobar al enviar la tolerancia de 0.5 % y la zona de entrada; el relleno puede exceder el límite autorizado por el slippage. **B.** Limitada al precio máximo autorizado, con caducidad (regla nueva). | **A** |
| Q62 | Stop con el proceso detenido: el exchange simulado vive en nuestro proceso. | **A.** Al arrancar, revisar las velas observadas según Q65 desde la última observación; si el stop se tocó, rellenar como lo haría el exchange. **B.** Evaluar solo el precio actual y aplicar el cierre protector. | **A**; TC-STOP-003 queda SINTÉTICO hasta IMPL-6. |
| Q63 | Fiscal Ledger en Paper. REQ-G-P08 sigue PENDING. | **A.** Interpretación para Paper: archivo separado, mismo DDL y motor, `exchange = 'PAPER'`, tipo de cambio de Binance marcado como no fiscal, BCI diferido; TC-FL sobre el archivo de Paper y el real vacío. Se aparta de la letra de REQ-G-038 y REQ-G-113. **B.** Escribir en `trades.db` con marca (contamina el libro fiscal). **C.** Integrar ya el BCI de Banxico. | **A** |
| Q64 | Operación continua (DEC-017 Q41), vigilancia externa (REQ-G-035) e IP pública (REQ-G-036). | **A.** Todo en IMPL-5, incluido el despliegue en Laptop B y el servicio externo. **B.** En IMPL-5 el proceso, el reinicio automático y el emisor del latido; despliegue en Laptop B y elección del servicio declarados diferidos a antes de G7; REQ-G-036 se aplica solo con clave (IMPL-6). **C.** Diferir todo. | **B** |
| Q65 | Cómo observa el precio el exchange simulado y la segunda capa (contrato silente). | **A.** Velas públicas de 1 min (REST), al menos cada 60 s y en cada reconciliación. **B.** WebSocket de operaciones (más fino, más código). **C.** Solo velas H4 cerradas (hasta 4 h de retraso). | **A** |
| Q66 | Canal de la salida manual del propietario (exigida por el contrato; canal silente). | **A.** Comando de Telegram sobre el transporte abstracto, con verificación de identidad y confirmación; probado con transporte falso. **B.** CLI local. **C.** Sin salida manual en IMPL-5. | **A** |

## 6. Secuencia

FEAT-029 → 030 → 031 → 032 → 033 → 034 → 035 → 036. Por FEAT: implementación → QA independiente de solo lectura → corrección → verificación del Lead y suite completa → commit. FEAT-029, 032, 033 y 035 son críticas: re-verificación focalizada antes del commit. Al final: QA de cierre y G4 con alcance IMPL-1..5; después G5, G6 y G7.

## 7. Almacenamiento y dependencias

SQLite (biblioteca estándar) para el exchange simulado y el Fiscal Ledger; auditoría append-only existente. No se prevén dependencias nuevas.

## 8. Riesgos y comprobabilidad

- Un exchange simulado no demuestra el comportamiento de Binance (OCO, filtros, latencia, rechazos): las pruebas que dependan de él se clasifican SINTÉTICO y se repiten en IMPL-6.
- TC-STOP-009..011 (OCO / take-profit) son SINTÉTICO hasta IMPL-6.
- Sin estrategia aprobada (Q58), la operación continua no genera órdenes: G7 liberaría infraestructura, no una estrategia validada.
- Las pruebas con transporte falso y respuestas LLM fijas no demuestran el flujo con servicios reales.

## Decisión adicional (2026-12-09)

DEC-049: `EarlyCloseCandle` se trata como `DataUnavailable` (fail-closed, reintento, sin precios estimados). DEC-048: parámetros técnicos de FEAT-034.

## Cierre (2026-12-09)

DEC-052: IMPL-5 CERRADA (G4 IMPL-1..5 PASS CON OBSERVACIONES); se crea WP-9a «Paper operable» previo a G5.

## Entrada de G5 (2026-12-10)

DEC-067: FEAT-043 DONE (condiciones 1 y 2 de DEC-066). Quedan las condiciones 3 y 4.

DEC-068: plan de las condiciones 3 y 4 en `G5_entrada_plan.md` (pendiente de aprobación).
