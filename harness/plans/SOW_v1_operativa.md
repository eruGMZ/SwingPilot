# SOW — Primera versión operativa de SwingPilot (Paper Trading)

> **Nota de estado (2026-12-10, DEC-066):** la secuencia y los estados de este documento están desactualizados. Mandan las DEC. IMPL-4 e IMPL-5 están cerradas (DEC-042, DEC-052) y WP-9a también (DEC-066). Ruta vigente: G5 → G6 → G7. Live sigue fuera de v1. El texto original se conserva sin cambios.

**Fecha:** 2026-11-30  
**Estado:** PROPUESTA — no es autorización, no es DEC, no modifica el contrato  
**Contrato vigente:** v1.14  
**Selección de sesión (propietario, 2026-11-30):** el final operativo de la primera versión es **Paper Trading + G7**. Live Trading es destino, no v1.  
**Pendiente de formalización:** una DEC en `docs/decisions/` si el propietario quiere elevar esta selección a autoridad documental. Hasta entonces, este archivo orienta a los agentes; no habilita IMPL-4, IMPL-5, OOS, LOCKBOX, D5/D6, preregistro confirmatorio ni Live.  
**Fuentes:** `docs/context/OWNEW_CONTEXT.md`; `docs/policies/AI_INTEGRATION.md` (fases 1–6 y modos); `implementation/architecture.md` §4 y §7; DEC-017, DEC-018, DEC-019, DEC-022; `feature_list.json` v1.27.1; `harness/gates/gate_status.json`; borrador externo `/home/erick/Descargas/RUTA_OPERATIVA_SWINGPILOT.md` (2026-11-30; insumo, sin autoridad).

---

> **Estado actualizado (2026-12-03, DEC-028..037):** CONF-010 RESOLVED (WP-0); D5/D6/D7 resueltas como decisiones (DEC-029/030); piloto TF H4 preregistrado como EXP-0002 y evaluado solo en Train → **REJECTED** (WP-1/WP-2, DEC-032..034); **IMPL-3 CERRADA** (DEC-037: FEAT-015..022 DONE; G4 PASS con alcance IMPL-1..3). WP-0..WP-6 completados. Deuda de v1: clasificador de régimen D1 y parámetros con Train (DEC-035 §1). **Siguiente paquete: WP-7 (IMPL-4 Risk Manager)**, que requiere plan, registro de FEATs y autorización de inicio. Las secciones siguientes conservan el texto original de 2026-11-30 para trazabilidad.

## 0. Cómo deben usarlo los agentes

1. Leer este SOW para saber **qué es v1** y **qué queda fuera**.
2. Ejecutar **solo** el trabajo que el propietario autorice en esa sesión.
3. No tratar este archivo como aprobación de fase, CR, gate ni release.
4. Si un paquete no está registrado en `feature_list.json`, no inventar FEATs: proponer el registro y esperar autorización.
5. Si aparece contradicción con una DEC o con el contrato, prevalecen DEC y contrato; registrar el conflicto, no resolverlo por suposición.

---

## 1. Tres horizontes (no mezclarlos)

| Horizonte | Qué es | Qué no es |
|---|---|---|
| **Destino** | Sistema asistido (Nivel 1) que puede operar BTC/USDT spot en Binance con capital personal, autorización humana por operación real, Risk Manager determinista y reconciliación. | Autonomía para disponer del capital; ejecución automática; futuros, margin o short. |
| **v1 operativa** | El ciclo completo funciona en **Paper Trading**, reproducible y auditable, con G5/G6/G7. Cero órdenes reales. | Live Trading; G7 no cambia el modo a Live. |
| **Rebanada actual** | IMPL-3 en curso (FEAT-015 DONE, FEAT-016 DONE, FEAT-017..022 IN_PROGRESS). D4 CERRADA. D5/D6 BLOQUEADAS. CONF-010 OPEN (O3/O4). | Cierre de IMPL-3, IMPL-4/5, evaluación confirmatoria, OOS/LOCKBOX. |

**Regla final del destino** (`OWNEW_CONTEXT.md`): SwingPilot es investigación y apoyo a decisiones bajo control del propietario. La autonomía técnica nunca equivale a autoridad sobre el capital.

**Regla de v1** (esta propuesta): la primera versión está hecha cuando el propietario puede responder **sí** a:

> ¿Puede SwingPilot investigar una estrategia con datos sellados, producir una decisión cuantitativa trazable, someterla a controles deterministas de riesgo y ejecutarla en paper trading sin acceder a dinero real, sin contaminar particiones reservadas y sin perder la evidencia para reconstruir el resultado?

---

## 2. Destino (ya decidido en documentos oficiales)

No es una recomendación nueva. Está fijado por DOC-001 y DOC-003:

| Parámetro | Valor autoritativo | Fuente |
|---|---|---|
| Estilo | Swing Trading, long-only, spot | OWNEW_CONTEXT |
| Instrumento | Solo BTC/USDT en Binance | OWNEW_CONTEXT |
| Capital inicial | $3,000 MXN, origen personal | OWNEW_CONTEXT |
| Riesgo por operación | 1.5% del capital de referencia | OWNEW_CONTEXT; RISK_POLICY |
| Drawdown mensual | 5%; al alcanzarlo, suspender y no reanudar solo | OWNEW_CONTEXT |
| Frecuencia | Máximo 8 operaciones/mes; cero es un resultado válido | OWNEW_CONTEXT |
| Autonomía | Nivel 1 — asistido; autorización humana **por cada operación real** | OWNEW_CONTEXT; DEC-001 |
| IA | Analiza y propone; no ejecuta ni cambia límites | AI_INTEGRATION |
| Modos | Research / Paper Trading / Live Trading, cambio protegido | AI_INTEGRATION; REQ-G-080 |
| Hosting de producción | Laptop B; desarrollo en Laptop A | DEC-007 Q22 |
| Interfaz de autorización | Telegram con botones; el backend valida | DEC-004 |
| Fiscal | Régimen 605; P08 (contador cripto) PENDING antes de obligaciones definitivas | DEC-003; REQ-G-P08 |

Live Trading (Fase 6 / IMPL-6) exige, además de v1: aprobación humana específica del cambio de modo; G5/G6/G7 ya en PASS; credenciales privadas de permisos mínimos; reconciliación real; P08 o aceptación explícita del riesgo fiscal residual; plan de rollback y stop en Binance (CR-002 / DEC-006). **Ningún agente puede habilitar Live.**

---

## 3. Definition of Done — v1 (Paper + G7)

La primera versión está hecha únicamente cuando **todas** las condiciones siguientes son verdaderas. Los criterios de `feature_list.json` y las pruebas ejecutadas prevalecen sobre esta lista si hay matiz contractual.

### A. Gobernanza

- [ ] Contrato vigente identificado (hoy v1.14) y CRs posteriores con aprobación humana.
- [ ] CONF-010: O3 y O4 verificados **antes** de habilitar el pipeline de evaluación; el cierre formal del conflicto lo decide el propietario.
- [ ] D5/D6 siguen bloqueadas hasta autorización separada; no se usan como atajo.
- [ ] EXP-0001 y ANT-MR-H1 constan como procedencia (DEC-022). Un **nuevo** preregistro del piloto TF H4 sigue pendiente de congelarse.
- [ ] No hay Live ni cliente privado de órdenes.

### B. Investigación (IMPL-3, sin OOS/LOCKBOX)

- [ ] FEAT-015 DONE y SNAP-0001 verificable por hashes (ya cumplido a 2026-11-29; se conserva).
- [ ] FEAT-017: backtest Train y Walk-Forward Train+Val reproducibles, con `trials_count` según el contrato, sin look-ahead.
- [ ] OOS y LOCKBOX sellados, bloqueados y sin consumo.
- [ ] FEAT-018: etiqueta aprobada o `UNCLASSIFIED`; parámetros de régimen justificados con Train y aprobados.
- [ ] FEAT-019: registro/promoción/degradación; `NO_ACTIVE_MODEL`; sin inferencia productiva.
- [ ] FEAT-020: candidato, `NO_SETUP` o `ERROR` según contrato; piloto TF H4 en RESEARCH.
- [ ] FEAT-021: `TRADE_PROPOSAL` v1.1.0 válida o rechazo estructurado.
- [ ] FEAT-022: ciclo local E1..E9 reproducible, sin órdenes ni IA no autorizada.

**Tope de profundidad de IMPL-3:** no abrir CRs metodológicas nuevas salvo que bloqueen el DoD de v1. Paper no exige estrategia APPROVED ni consumo de OOS/LOCKBOX (DEC-017 Q43: IMPL-3 puede cerrar con `NO_SETUP`).

### C. Riesgo y paper (IMPL-4 e IMPL-5; aún no registrados como FEAT)

- [ ] IMPL-4 registrado y DONE: ninguna propuesta llega a ejecución simulada sin autorización vigente del Risk Manager; sizing, límite mensual, fail-safe y Telegram de autorización.
- [ ] IMPL-5 registrado y DONE: Execution Engine simulado; entrada, vigencia, salida, stop, parciales, costes; reconciliación; Laptop B continua queda **dentro** de IMPL-5 según DEC-017 Q41, o se declara explícitamente diferida si el propietario lo recorta.
- [ ] Criterios DONE-PARTIAL de IMPL-1/2 que apuntan a IMPL-4/5 quedan DONE o se documenta el recorte aprobado.

### D. Gates y seguridad

- [ ] G4 reevaluado con alcance IMPL-3, y de nuevo al cerrar IMPL-4 e IMPL-5.
- [ ] G5 PASS (integración, aceptación, regresión, E2E paper).
- [ ] G6 PASS (credenciales, Train/OOS/LOCKBOX, look-ahead, fail-safe; obligaciones RR-01, RR-02, SEC-R1-04).
- [ ] G7 PASS con frase explícita del propietario. **G7 no habilita Live.**

### E. Resultado observable

- [ ] Al menos un candidato válido completa el ciclo hasta ejecución simulada y conciliación.
- [ ] Al menos un `NO_SETUP` completo no llama al LLM.
- [ ] Al menos una propuesta inconsistente se rechaza sin afectar posiciones abiertas.
- [ ] Autorización vencida bloquea el flujo.
- [ ] Alteración de snapshot, manifiesto o autorización falla la verificación.
- [ ] Replay determinista con los mismos artefactos reproduce el resultado.

### Comportamiento del propietario en v1

1. Verificar una snapshot sellada.
2. Correr backtest/replay solo en particiones autorizadas.
3. Inspeccionar candidatos, rechazos y motivos.
4. Revisar Risk Manager y la propuesta normalizada.
5. Correr paper: entrada, vigencia, salida, protección.
6. Conciliar posición virtual, saldo, costes y resultado.
7. Exportar o consultar la trazabilidad de una corrida.
8. Ver de forma explícita cuándo falta autorización.

La interfaz prevista es Telegram (DEC-004) más las herramientas locales de investigación. v1 no es un dashboard de rentabilidad.

---

## 4. Fuera de alcance de v1

- Live Trading, credenciales privadas de Binance, órdenes reales.
- Cambio de modo Research/Paper → Live por un agente.
- Evaluación OOS o LOCKBOX.
- Estrategia APPROVED como requisito de cierre de v1.
- Modelo ML entrenado o inferencias productivas.
- Nuevos pares, exchanges, derivados, margin, short, copy trading.
- Capital de WeirdCow o fondos prestados.
- Resolver P08 (contador) como bloqueo de **Paper**; sí es bloqueo de obligaciones fiscales definitivas y se recomienda iniciarlo en paralelo hacia Live.
- CR-017 (fuente de noticias/macro): no es prerrequisito del piloto BTC/USDT.

---

## 5. Paquetes de trabajo para agentes

Cada paquete es lo que un agente **debe lograr** cuando esté autorizado. La columna «Ahora» indica si hay autorización vigente al 2026-11-30 (`session-handoff.md`: no hay trabajo autorizado pendiente).

| ID | Paquete | Objetivo verificable | Agentes | Ahora | Bloqueos / autorización humana |
|---|---|---|---|---|---|
| WP-0 | Gobierno previo a evaluación | O3 y O4 con evidencia independiente; CONF-010 listo para que el propietario lo cierre o lo mantenga | Orquestador (solo lectura + registro); QA independiente | No | El propietario no autoriza el pipeline hasta O3/O4 |
| WP-1 | Procedencia y preregistro del piloto | Antecedente EXP-0001 ya documentado (DEC-022). Congelar preregistro TF H4 (ATR, EMA200, ADX14, salida, D1/H4/H1) | Orquestador (expediente); Implementador solo tras autorización | No | DEC-018 decisión 4; D5 (orden de exploración) y D6 (k y umbrales) bloqueadas |
| WP-2 | FEAT-017 evidencia Train | Backtest Train + Walk-Forward Train+Val; `trials_count` contractual; sin OOS/LOCKBOX | Implementador; QA | No | WP-0 y WP-1; CONF-010 |
| WP-3 | FEAT-018 régimen | Parámetros justificados con Train y aprobados; truncado sin look-ahead; o permanecer `UNCLASSIFIED` si no se aprueban | Implementador; QA | No | Aprobación de cortes/ventana/histéresis (DEC-018) |
| WP-4 | FEAT-019 ML infra | Registro, hash, promoción, degradación, `NO_ACTIVE_MODEL` | Implementador; QA | Parcialmente avanzado; cierre no autorizado | Sin modelo productivo |
| WP-5 | FEAT-020/021/022 | Candidato/`NO_SETUP`/`ERROR`; propuesta v1.1.0; ciclo E1..E9 local | Implementador; QA | Código autorizado históricamente; cierre y QA independiente pendientes | Corridas LLM reales solo a petición (DEC-017 Q47, $0.50) |
| WP-6 | Cierre IMPL-3 | FEAT-017..022 DONE o recorte aprobado; QA independiente; G4 alcance IMPL-3 | QA (sesión distinta); Orquestador registra | No | El implementador no aprueba su trabajo |
| WP-7 | IMPL-4 Risk Manager | Registrar FEATs; conectar síntesis → Risk Manager; vigencia; sizing; límite mensual; fail-safe; Telegram | Orquestador (plan); Implementador; QA | **No iniciado, no registrado** | Requiere plan + DEC + autorización de inicio, como IMPL-2/3 |
| WP-8 | IMPL-5 Paper Trading | Registrar FEATs; Execution Engine simulado; órdenes/parciales/costes; reconciliación; criterio de salida de architecture.md §7 fila 5 | Orquestador (plan); Implementador; QA | **No iniciado, no registrado** | Depende de WP-7; DEC-017 Q41 (Laptop B) |
| WP-9 | G5 / G6 / G7 | Integración E2E paper; auditoría de seguridad; release humano de la versión Paper | QA; Security Auditor; propietario (G7) | No | G3/G7 no se autoaprueban; G7 ≠ Live |

**IMPL-6 (Live)** no es paquete de v1. Se planifica solo después de WP-9, con DEC específica de cambio de modo.

### Brief mínimo para cualquier agente de implementación

```text
Objetivo del paquete: <WP-n>
v1: Paper Trading + G7. Live fuera de alcance.
Contrato: v1.14. No modificar contrato sin CR aprobada.
Prohibido: OOS, LOCKBOX, D5/D6, credenciales privadas, órdenes reales,
           commit/push, gasto de IA, habilitar pipeline de evaluación.
Hecho solo con: criterio en feature_list + implementación + prueba +
                ejecución + evidencia. Nadie aprueba su propio trabajo.
Al terminar: handoff mínimo (archivos, pruebas, bloqueos, siguiente WP).
Límite: no abrir trabajo de otro WP.
```

---

## 6. Estado real frente al borrador de ruta

Correcciones respecto de `/home/erick/Descargas/RUTA_OPERATIVA_SWINGPILOT.md`. Ese archivo acierta el final Paper y la exclusión de Live; **no** es fuente de verdad.

| Afirmación del borrador | Estado en el Harness |
|---|---|
| EXP-0001 «documentación incompleta» | Procedencia **registrada** (DEC-022): ejecución UNKNOWN, cota de 4 configs, no es preregistro nuevo |
| Q42 pendiente | Q42 **decidida** (DEC-018: B+D). Faltan parámetros justificados con Train |
| CR-018 propuesta | CR-018 **aprobada** (DEC-019); contrato desde v1.6 |
| FEAT-018/020/021/022 como si empezaran de cero | IN_PROGRESS; hay código, pruebas y `blocked_by` de criterios, no estado BLOCKED de funcionalidad |
| «Cerrar CONF-010» como paso 0 simple | El propietario **mantuvo OPEN** (2026-11-25) hasta O3 y O4; no hay pipeline habilitado |
| IMPL-4/5/6 descritos | Correctos como fases de `architecture.md` §7; **no existen FEATs** todavía (`feature_list.json` solo registra IMPL al iniciarla) |
| G4 PASS | PASS con alcance IMPL-1 e IMPL-2; se reevalúa al cerrar IMPL-3+ |
| Operaciones locales del usuario | Completar con Telegram (DEC-004), no solo CLI de investigación |

Lo que el borrador acierta y este SOW conserva: ciclo datos sellados → investigación preregistrada → motores → propuesta → Risk Manager → autorización → ejecución **simulada** → reconciliación; fail-closed; sin look-ahead; G7 ≠ Live.

---

## 7. Camino más corto hacia capital real (fuera de v1, sin saltar Paper)

El destino sí es operar con activos reales. El atajo de saltar Paper viola OWNEW_CONTEXT (Nivel 1), AI_INTEGRATION (Fase 6), DEC-017 (sin operaciones reales) y G6.

Orden que minimiza tiempo hasta Live **sin romper gobernanza**:

1. Cerrar v1 (WP-0..WP-9). Paper es el banco de pruebas del mismo flujo que Live usará.
2. En paralelo a IMPL-4/5 (no bloquea Paper): iniciar P08 con contador cripto.
3. Tras G7 Paper: DEC de cambio de modo, credenciales mínimas, pruebas controladas, stop en Binance, reconciliación real → IMPL-6.

DEC-006 ya documenta que, con $45 MXN de riesgo y expectancy 0.10 R, la expectativa es ~$36 MXN/mes. v1 valida el sistema; no promete rentabilidad.

---

## 8. Decisiones humanas todavía abiertas (no las toma un agente)

1. ¿Se eleva esta selección (v1 = Paper + G7) a DEC formal?
2. ¿Se autoriza el trabajo de O3/O4 para poder cerrar o mantener CONF-010 con evidencia?
3. ¿Qué parámetros se congelan en el preregistro TF H4 (ATR, salida, papel de D1/H1)?
4. ¿Se autoriza D5 (orden de exploración) y D6 (k y umbrales), o el piloto de Paper usa solo Train+Val sin ventanas reservadas?
5. ¿Se aprueban los parámetros de régimen tras justificación con Train?
6. ¿Laptop B continuo es obligatorio en IMPL-5 o se recorta?
7. ¿Se autoriza elaborar el plan de IMPL-4 (registro de FEATs) solo **después** de WP-6, o se permite redactarlo en paralelo sin implementar?

Toda respuesta debe quedar en `docs/decisions/`, con traza en `progress.md` y, si cambia alcance, CR.

---

## 9. Criterio de no avance

No avanzar el paquete afectado si:

- el preregistro confirmatorio no está congelado y el trabajo lo exige;
- la frontera Train/Val/OOS/LOCKBOX es dudosa;
- `trials_count` no sigue la regla contractual;
- la evidencia no es reproducible;
- OOS o LOCKBOX se abrirían sin autorización;
- un cambio contractual iría sin CR;
- el trabajo toca ejecución real, credenciales privadas o Live;
- el agente estaría aprobando su propio cierre.

---

## 10. Relación con planes existentes

| Documento | Relación |
|---|---|
| `harness/plans/IMPL-3_plan.md` | Plan de fase vigente (DEC-017). Este SOW no lo sustituye; lo enmarca como WP-0..WP-6. Partes de IMPL-3_plan.md están desactualizadas (Q42, CR-018, EXP-0001, SNAP-0001); prevalece el estado de `feature_list.json` y las DEC. |
| `harness/plans/IMPL-2_plan.md` | Cerrado. Sus DONE-PARTIAL se completan en WP-7/WP-8. |
| Ruta externa 2026-11-30 | Insumo. Este SOW es el artefacto interno equivalente, aún sin DEC. |

**Siguiente acción autorizada tras publicar este archivo:** ninguna de implementación. El propietario decide si hay DEC, si se trabaja WP-0, o si se autoriza otro recorte.
