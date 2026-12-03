# IMPL-4 «Integración con riesgo» — Plan

**Estado:** APROBADO rev. 2 (DEC-038, 2026-12-03): Q48–Q57 resueltas con las recomendaciones (Q52 = B, CONF-012 OPEN). FEAT-023..028 registradas en `feature_list.json`. Inicio de la implementación autorizado.
**Autorización de esta redacción:** propietario, 2026-12-03: «authorize IMPL-4 planning». No autoriza código, registro de FEATs, CRs ni corridas LLM.
**Revisión independiente:** «Opus decision manager», 2026-12-03, solo lectura: **CONFORME CON OBSERVACIONES** (F1–F11). La rev. 2 incorpora todos los hallazgos; los que requieren decisión pasan a Q55–Q57.
**Fuente:** architecture.md §3.3, §3.4, §3.6, §6, §7 fila 4; requirements.md Módulos 2–4 (REQ-G-010..045), REQ-G-059, REQ-G-080..083, REQ-G-096; api_contracts.md §2, §4, §5, §6; data_flow.md §1 (Fases 5–6) y §6; test_plan.md §3, §4, §8, §8.1, §8.3, §8.6, §8.8, §9; docs/policies/RISK_POLICY.md; DEC-004, DEC-008, DEC-010, DEC-011, DEC-012; SOW v1 §3C, §3E y WP-7; DEC-037. Contrato vigente v1.14 (sin cambios).
**Criterio de salida (architecture.md §7, fila 4):** ninguna propuesta llega a ejecución sin autorización válida del Risk Manager. Como el Execution Engine es de IMPL-5 (architecture.md §3.4), en IMPL-4 se **demuestra en la frontera de la puerta de ejecución** (§1, FEAT-026) y TC-AC-09 (a–d) contra el Execution Engine real queda como regresión obligatoria de IMPL-5 (Q53).

## 1. Alcance propuesto (FEAT-023..028)

| FEAT | Contenido | Requisitos / pruebas del contrato |
|---|---|---|
| FEAT-023 | **Risk Manager determinista — validación y sizing.** Equity (`Cash + MarketValue`, USDT y MXN), `RiskBudget = Equity × 0.015`, sizing `Q` con comisión, slippage y redondeo por stepSize/minQty/minNotional; **verificación de saldo suficiente** (RISK_POLICY «Restricciones de ejecución»; regla en Q55); las 14 verificaciones secuenciales de la Fase 5; salidas RISK_APPROVED (§4.2) y RISK_REJECTED (§4.3) con `risk_rules_version`; Fail-Closed (INV-012); sin LLM ni estado implícito. Las verificaciones 7 (posición o entrada pendiente), 11 (bloqueos activos) y 13 (duplicidad) leen el conjunto de bloqueos y el almacén de operaciones **por interfaces**: hasta que existan FEAT-024/026, la implementación provisional falla cerrada (nunca aprueba). Esas verificaciones cierran en FEAT-024 y FEAT-026. Aritmética decimal determinista. | REQ-G-012..016, 026, 028, 029, 041; INV-001..008, 010, 012; TC-PS-001..006 + TC-PS de saldo insuficiente (nuevo, Q55); TC-PARAM-002/004; TC-AC-08 |
| FEAT-024 | **Estados, bloqueos y modo seguro del Risk Manager.** Los 8 estados como conjunto de causas coexistentes; activación y liberación de cada bloqueo (drawdown con `MonthlyBaseline` congelado, racha de 3 pérdidas con liberación en 4 pasos, límite mensual con liberación automática al cambio de mes, DATA_UNAVAILABLE, EXCHANGE_DESYNC, MANUAL_REVIEW); fuentes de MANUAL_REVIEW en IMPL-4: transición no listada y fallo con estado conservado (REQ-G-037 regla 3), más las que fije Q57; acciones de protección disponibles en todo estado; validación de STOP_ADJUSTMENT_REQUESTED (INV-009); **modo seguro al arrancar** (REQ-G-038, REQ-G-P26) hasta confirmación del propietario; estado serializable y durable; reloj inyectable (congelación de `MonthlyBaseline`, conteo mensual); estados reales para el control previo a la Fase 3 (`PRE_PHASE3_BLOCK`, REQ-G-096 (3)) según Q56. REQ-G-022 acción (2) (cancelar entradas pendientes) queda como **gancho de IMPL-5**, sin contarse como cobertura. | REQ-G-020..025, 027, 029, 030, 038 (modo seguro), 096 (3); INV-002, 003, 009, 010, 011; TC-PARAM-005; TC-REC-009 (parte de IMPL-4); DEC-010 Q28; dependencia de FEAT-020/022 (DEC-037) |
| FEAT-025 | **Auditoría del Risk Manager.** Los 14 tipos de evento de §6 con inputs, fórmula, resultado, estados antes/después, `component_version`, `policy_version`, `operation_id` y **`account_source`**; inmutables; reconstrucción de cada decisión. ORDER_EXECUTION, POSITION_CLOSE y REALIZED_LOSS solo pueden producirse con eventos sintéticos en IMPL-4. Definición de TC-RM-01..16 (los 16 criterios de REQ-G-030), cada uno clasificado **COMPLETO** o **SINTÉTICO** (§7). | REQ-G-030 (16); api_contracts.md §6; TC-SEC-004 |
| FEAT-026 | **Operación previa a la ejecución, backend de autorización y puerta de ejecución.** Máquina de estados REQ-G-037 de `PROPOSED` a `AUTHORIZED` y sus terminales (`RISK_REJECTED`, `AUTH_REJECTED`, `AUTH_EXPIRED`, `INVALIDATED`), persistida antes de cada acción externa (el envío de la solicitud por Telegram es la acción externa de `RISK_APPROVED → AWAITING_AUTH`); transición no listada → Fail-Closed; contrato de autorización humana §5; `valid_until_utc` con la hora del backend inmediatamente antes del envío; vigencia de 30 min (AUTHORIZATION_EXPIRED); fallo de envío según Q57; **revocación por el propietario** (`AWAITING_AUTH`/`AUTHORIZED → INVALIDATED`); invalidación al arrancar de los estados previos a la ejecución (REQ-G-038, parte). **Integridad de la autorización:** hash de contenido de la autorización al pasar a `AUTHORIZED` (`risk_authorization_id`, `proposal_id`, cantidad máx., entrada máx., stop mín., `valid_until_utc`); la puerta lo recalcula y rechaza un registro alterado (AC-026-5; la cita original «SOW §3E» no existe en `SOW_v1_operativa.md`, corregida tras la QA de FEAT-026). **Puerta de ejecución estructural:** única función que re-verifica autorización, vigencia, identidad, instrumento, dirección, cantidad, precio (tolerancia 0.5 %) y condiciones de riesgo y produce el único objeto de veredicto aceptado por la ruta de envío de órdenes; prueba estática de que no hay otra ruta. | REQ-G-032 (1–2), 037, 038 (parte), 039, 040, 042, 043; INV-008; TC-OPS-STATE-001..003; TC-AUTH-001/002; TC-PARAM-001; TC-REC-001, TC-REC-003 (variante IMPL-4: fallo de escritura antes del envío por Telegram), TC-REC-004; TC-INV-008-A/B contra la puerta; TC-AC-09 (a–d) en la frontera |
| FEAT-027 | **Telegram Bot (autorización y avisos).** Solicitud con propuesta, cálculos de riesgo, estrategia y evaluación del Risk Analyst con sus desacuerdos; botones Aprobar/Rechazar y revocación; solo el usuario del propietario (UNAUTHORIZED_APPROVAL_ATTEMPT); token como secreto; botones vencidos sin efecto; confirmación del propietario para salir del modo seguro; solicitudes de liberación de bloqueos; avisos de AI_BUDGET_WARNING y de liberación del límite mensual. El backend valida cada acción (Telegram no es fuente de autoridad). | REQ-G-033, 038, 039; architecture.md §3.6; DEC-004 Q5; TC-SEC-006/007; TC-FLOW-003; TC-AC-06 (parte Telegram) |
| FEAT-028 | **Ciclo Fase 4 → Fase 6 (criterio de salida de IMPL-4).** TRADE_PROPOSAL normalizada → Risk Manager → Risk Analyst solo tras RISK_APPROVED (consultivo; fallo persistente → ciclo sin propuesta) → solicitud por Telegram → autorización, rechazo, revocación o vencimiento → puerta de ejecución. Prueba de que ninguna ruta alcanza la frontera de ejecución sin autorización válida; reverificación de las prohibiciones de REQ-G-059 sobre capital y límites de riesgo. La elegibilidad de la versión de la estrategia (ET-10, AI_INTEGRATION.md) sigue en el Strategy Engine, con cableado de producción en IMPL-5 (DEC-037); el Risk Manager no la duplica. | data_flow.md §1 Fases 5–6; REQ-G-011, 041, 044, 045, 055, 059; TC-FLOW-002/003; TC-AC-05, 06, 09, 10, 11 |

Los criterios de aceptación definitivos de cada FEAT se redactan al registrarlas, con aprobación del propietario (como en IMPL-3).

## 2. Deuda de fases anteriores que IMPL-4 debe cerrar

| Origen | Ítem diferido a IMPL-4 | FEAT que lo cubre |
|---|---|---|
| FEAT-006 (DONE-PARTIAL) | Envío del aviso AI_BUDGET_WARNING por Telegram | FEAT-027 |
| FEAT-007 (DONE-PARTIAL) | TC-SEC-006 completo (token de Telegram) y TC-SEC-007 (remitente no autorizado) | FEAT-027 |
| FEAT-007 (DONE-PARTIAL) | Prohibiciones de REQ-G-059 sobre capital, límites de riesgo y registros fiscales | FEAT-028 (capital y límites); la parte del Fiscal Ledger sigue en IMPL-5 |
| FEAT-011 (DONE-PARTIAL) | RISK_APPROVED real y visibilidad en Telegram (TC-FLOW-003) | FEAT-023, FEAT-027, FEAT-028 |
| FEAT-012 (DONE-PARTIAL) | Paso por el Risk Manager y desacuerdos en Telegram (TC-AC-06, parte Telegram) | FEAT-027, FEAT-028 |
| FEAT-020/022 (DEC-037) | Estados reales del Risk Manager en el control previo a la Fase 3 | FEAT-024 (según Q56) |
| FEAT-020 (observación DEC-031) | Límite mensual en el motor | FEAT-024 |

Quedan fuera (siguen en IMPL-5 o G6): FEAT-003 TC-AC-04 completo, FEAT-014 TC-AC-03/04 hasta ORDER_FILLED, FEAT-007 credenciales de Binance (IMPL-6) y los ítems de G6.

**Conciliación detectada (no es alcance de IMPL-4):** FEAT-002 y FEAT-010 siguen DONE-PARTIAL con ítems diferidos a IMPL-3 (versionado de estrategias; STRATEGY_CANDIDATE real), y IMPL-3 ya está CERRADA. Propuesta: revisarlos en DEC-038 y pasarlos a DONE si la evidencia de FEAT-020 los cubre.

## 3. Fuera de alcance (propuesto)

- Execution Engine (simulado o real), órdenes, ejecuciones parciales, stops en el exchange, cierre protector, reconciliación con Binance y Fiscal Ledger: IMPL-5. Los estados `ENTRY_PENDING` en adelante y la recuperación al arrancar de esos estados: IMPL-5. Cancelación de entradas pendientes por bloqueo (REQ-G-022 (2)): gancho para IMPL-5.
- Cuenta virtual de Paper (saldo, posición, PnL realizado): IMPL-5. IMPL-4 consume el estado de la cuenta por una interfaz (Q48).
- Cambio de modo Research → Paper (REQ-G-080): IMPL-5, al existir la ejecución simulada.
- RISK_REQUIRES_REVIEW: no se emite en v1 si se adopta Q52 B (CONF-012).
- Endpoints privados de Binance, credenciales de Binance, órdenes reales y Live.
- OOS, LOCKBOX y cambios en la deuda de FEAT-018.
- Latido, vigilancia externa e IP pública (REQ-G-035/036): IMPL-5 (operación continua).

## 4. Decisiones del propietario (Q48–Q57)

| Q | Tema | Opciones | Recomendación del Orquestador |
|---|---|---|---|
| Q48 | **Origen del estado de la cuenta antes de IMPL-5.** El contrato calcula el equity con saldos reales (REQ-G-012; RISK_POLICY criterio 1). | A) Interfaz `AccountState` (efectivo, BTC, precio, tipo de cambio, comisión, filtros, marca de tiempo, `account_source`); la cuenta virtual de Paper la implementa IMPL-5. B) Adelantar la cuenta virtual a IMPL-4. | **A**, con tres condiciones en DEC-038: en Paper, «saldos reales» = la cuenta del libro de Paper; un proveedor de fixtures no puede seleccionarse en ningún modo de ejecución (guarda de modo + prueba); sin proveedor → DATA_UNAVAILABLE, nunca un valor por defecto. |
| Q49 | **Capital inicial de Paper y `MonthlyBaseline`.** | A) $3,000 MXN (REQ-G-010, REQ-G-021). B) Otro valor. | **A**: la cuenta de Paper se fondea con 3,000 MXN convertidos a USDT con el tipo de cambio vigente al iniciar Paper, con la conversión auditada (REQ-G-021: «si ese es el equity efectivo»). |
| Q50 | **Comisión sin API privada.** DEC-004 Q3: «el mayor entre la comisión real de la cuenta y 0.10 % por lado». | A) DEC (sin CR; RISK_POLICY admite «tasas reales o conservadoras configuradas»): el Risk Manager conserva `max(comisión de la cuenta o ausente, 0.10 %)`; en Paper la cuenta no informa comisión → 0.10 %; el simulador de IMPL-5 cobra exactamente la comisión usada en el sizing; Live sigue leyéndola por API. B) Comisión no verificable → Fail-Closed (Paper nunca aprobaría). | **A.** Mantiene TC-PARAM-004 comprobable y evita que el PnL simulado incumpla INV-001 sin detección. |
| Q51 | **Telegram real.** Token e ID de usuario del propietario como secretos en `.env` (REQ-G-033). | A) Transporte abstracto probado con transporte falso; una prueba de humo real con el bot del propietario solo con línea de DEC específica. B) Solo transporte falso; bot real en IMPL-5. C) Bot real desde el inicio. | **A.** El propietario crea el bot y escribe `.env` en persona; el fallo de envío real sigue Q57. |
| Q52 | **RISK_REQUIRES_REVIEW.** architecture.md §3.3 obliga a generarlo, pero el contrato no tiene esquema de salida (§4 solo 4.2/4.3), ni transición en REQ-G-037 (`PROPOSED → RISK_APPROVED | RISK_REJECTED`), ni disparadores. Definirlo **cambia el contrato (CR)**; una DEC no basta. | A) CR ahora (esquema §4, transición, disparadores). B) No se emite en v1: lo no aprobable termina en RISK_REJECTED o Fail-Closed; registrar **CONF-012** con la regla provisional y diferir la CR a después de v1. | **B + CONF-012** (registrado OPEN en `implementation/conflict_register.md`). |
| Q53 | **Frontera con IMPL-5.** | A) IMPL-4 cubre la operación hasta `AUTHORIZED` y entrega la puerta estructural; IMPL-5 la invoca antes de cualquier orden simulada. B) Otra división. | **A**, registrando en DEC-038: salida de IMPL-4 «demostrada en la frontera de la puerta»; TC-AC-09 (a–d) contra el Execution Engine real es regresión obligatoria de IMPL-5. |
| Q54 | **Corridas LLM reales en IMPL-4.** | A) Ninguna planificada; fixtures. Una corrida real exige corregir antes O-D3-1/O-D3-2 y una DEC «AUTORIZA: CORRIDA-LLM <run_ref>». B) Planificar una con tope propio. | **A.** |
| Q55 | **Saldo insuficiente.** Con 3,000 MXN y presupuesto de 45 MXN, si el stop está a menos de ~1.2 % del precio de entrada, el nocional de `Q` supera el equity (sin apalancamiento, INV-004). Ninguna regla dice si se rechaza o se reduce. | A) Reducir `Q` a lo que el saldo permite, redondear hacia abajo, recalcular `RiskEffective` y auditarlo. B) RISK_REJECTED. | **A** (DEC; REQ-G-014 y RISK_POLICY ya permiten «rechaza o reduce»). Reducir nunca aumenta el riesgo; nueva prueba TC-PS de saldo insuficiente. |
| Q56 | **Fail-Closed antes de IMPL-5 frente al control previo a la Fase 3.** Sin proveedor de cuenta, el equity es desconocido → DATA_UNAVAILABLE → todo ciclo termina antes del LLM (REQ-G-096 (3)), incluidos los ciclos de Research de IMPL-3 (como FEAT022-R1). | A) El conjunto de bloqueos del Risk Manager rige el control previo a la Fase 3 solo en Paper y Live (donde hay entradas); en Research se conserva el comportamiento actual. B) Rige en todos los modos (Research queda bloqueado hasta IMPL-5). | **A.** En Research no hay entradas posibles; B inutiliza la investigación sin ganancia de seguridad. |
| Q57 | **Fallo del envío de la solicitud por Telegram** (`AWAITING_AUTH` ya persistido). REQ-G-037 regla 3 conserva el estado y exige Fail-Closed por estados del Risk Manager; un fallo de Telegram no es DATA_UNAVAILABLE ni EXCHANGE_DESYNC. | A) La operación pasa a `INVALIDATED` (permitido desde `AWAITING_AUTH`), sin bloqueo nuevo; aviso en el siguiente envío correcto. B) `INVALIDATED` + MANUAL_REVIEW (requiere liberación humana). | **A.** Ninguna orden es posible sin autorización; un bloqueo manual por una caída del canal no añade seguridad. |

## 5. Secuencia propuesta

1. El propietario responde Q48–Q57 → DEC-038 (aprobación de la planificación) y registro de FEAT-023..028 en `feature_list.json` con status PENDING y criterios de aceptación definitivos propuestos (con la clasificación COMPLETO/SINTÉTICO de cada TC-RM).
2. Revisión de los criterios por el propietario → autorización de inicio.
3. FEAT-023 + FEAT-025 (núcleo determinista y auditoría; verificaciones 7/11/13 por interfaz, falla cerrada).
4. FEAT-024 (estados, bloqueos, modo seguro) y conexión con el control previo a la Fase 3 según Q56.
5. FEAT-026 (operación, backend de autorización, almacenamiento durable, puerta estructural).
6. FEAT-027 (Telegram, transporte falso; prueba de humo real si Q51 = A y hay DEC).
7. FEAT-028 (ciclo Fase 4 → 6 y prueba del criterio de salida).
8. QA independiente por FEAT («Opus decision manager»), G4 con alcance IMPL-1..4 y aprobación de cierre del propietario.

Cada paso de código lo implementa «Sonnet implementer», lo revisa una sesión distinta y lo registra el Orquestador; el implementador no hace commit.

## 6. Almacenamiento y dependencias

- Estado del Risk Manager y operaciones: SQLite durable en `var/` (referencia no vinculante del contrato: `state.db`, tabla `operations`, CR-005 §E), escritura antes de cada acción externa.
- Auditoría: almacén append-only existente (`src/swingpilot/audit/event_store.py`, triggers que prohíben UPDATE y DELETE) o uno equivalente con la misma garantía.
- Dependencias nuevas: un cliente de la Bot API de Telegram (se elige al implementar FEAT-027; preferencia por HTTP simple sobre un framework). Ninguna otra prevista.

## 7. Riesgos registrados y comprobabilidad

- **Unidades y redondeo:** el sizing combina USDT, BTC y MXN; el redondeo hacia abajo no puede exceder el presupuesto (TC-PS-002/006). Aritmética decimal determinista.
- **Presupuesto pequeño frente a mínimos y saldo:** con $3,000 MXN el presupuesto ronda $45 MXN; minNotional puede impedir operaciones (REQ-G-015: rechazar, no ampliar) y los stops cercanos chocan con el saldo (Q55). Comportamiento del contrato, documentado.
- **Pruebas sin ejecución (TC-RM SINTÉTICO):** los criterios de REQ-G-030 que dependen de ejecuciones (1 saldos reales, 5 orden pendiente como posición/TC-INV-003-B, 8 PnL no realizado, 10 racha de pérdidas, 11 liberación en 4 pasos de RISK_POLICY) se prueban en IMPL-4 con un **contrato de eventos sintéticos igual al de IMPL-5** (ORDER_FILLED, POSITION_CLOSE con PnL neto tras comisiones, actualización a mercado); IMPL-5 solo sustituye la fuente. G4 al cierre de IMPL-4 acepta los SINTÉTICO solo con una obligación registrada de re-ejecución en IMPL-5.
- **RISK_REQUIRES_REVIEW** sin soporte contractual (Q52, CONF-012).

## 8. Documentos relacionados

- `harness/plans/SOW_v1_operativa.md` (WP-7)
- `docs/decisions/DEC-037_cierre-impl3.md`
- `docs/policies/RISK_POLICY.md`
- `implementation/conflict_register.md` (CONF-012)
- `docs/decisions/DEC-038_plan-impl4-integracion-riesgo.md` (aprobación del plan e inicio)
