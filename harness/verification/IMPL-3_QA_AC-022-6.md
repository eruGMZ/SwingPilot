# QA independiente — AC-022-6 (libro de corridas reales), correcciones del paso 3 de DEC-035 y revalidación de FEAT-022

**Fecha:** 2026-12-03 · **Autoridad:** DEC-035 §2 y anexo (puntos 1–6 y aclaración del punto 6) · **Revisor:** sesión «QA independiente» (Opus), solo lectura salvo este informe.
**Base:** HEAD `73975cf` + diff del árbol de trabajo (sin commit) + archivos nuevos, reconstruidos en una copia del scratchpad. Sin llamadas reales a LLM, sin gasto, sin escritura en el registro ni en `var/` real.
**Criterios:** AC-022-6 y DEC-017 Q47; AC-021-2 (QAC-01); AC-022-1..5 y -7 (revalidación); QAC-07 según la aclaración del punto 6.

## Veredicto

**NO CONFORME** para AC-022-6, por F1: la reserva del ciclo no cubre «1 reintento por llamada» en un caso alcanzable dentro del tope de 8000 tokens. No hay sobregasto en ningún caso (todo es Fail-Closed), pero la única corrida real autorizada puede perderse.
**CONFORME** para AC-021-2 (QAC-01), QAC-07 y la revalidación de AC-022-1..5 y -7.

## Ejecución

- `pytest tests/unit tests/security tests/integration` en la copia, con `RUN_ANTHROPIC_LIVE`, `RUN_BINANCE_PUBLIC_LIVE` y `ANTHROPIC_API_KEY` retirados del entorno y sin `.env`: **1968 passed, 5 skipped (las 5 pruebas live con costo o red, opt-in), 0 failed; código 0; 488 s**. Las 2 pruebas de integración de SNAP-0001 corrieron (no se saltaron).
- Validadores (`scripts/validate_{gates,manifest,requirements}.py`): código 0 los tres.
- `var/` real intacto: `var/ai_budget.db` con el mismo md5 antes y después (`0b24e641…`); `var/llm_run_ledger.db` y `var/feat022_*` no existen.

## Hallazgos

### F1 — MAYOR (AC-022-6; DEC-017 Q47 «reserva que incluya reintentos»; anexo p.1)

`worst_case_cycle_usd` (`src/swingpilot/ai/ledger.py:120-121`) acota cada salida de la Fase 3 que entra en la síntesis en `max_tokens + 2000` **bytes**. El adaptador, en cambio, reserva cada llamada a 1 token por **byte** de la entrada real (`src/swingpilot/ai/provider.py:191-197`). Una salida de 8000 tokens ocupa unas 3–4 veces más bytes, y los esquemas de salida no tienen `maxLength` ni `maxItems`, así que nada acota los bytes.

Reproducción por la ruta real del runner (`--dry-run` en proceso, transporte sintético con salidas válidas rellenadas; `usage` en tokens a 3.5 B/token):

| Salidas Fase 3 (bytes c/u) | Fallo de síntesis | Resultado |
|---|---|---|
| 20 000 | no | PROPOSAL_EMITTED |
| 20 000 | 1 truncada (`max_tokens`) | reintento cabe; PROPOSAL_EMITTED |
| 28 000 (≈ 8000 tokens) | no | PROPOSAL_EMITTED |
| 28 000 (≈ 8000 tokens) | 1 truncada | **reintento REFUSED** (queda 0.263; la llamada necesita ≈ 0.269) → **AI_FAILED** |

La reserva era de USD 0.3749. Con el `input_tokens` real de la síntesis (≈ 25 000), el umbral de fallo baja a unos 22–25 KB por salida, cerca del máximo observado (Haiku, 5816 tokens ≈ 20 KB).

Una cota en bytes correcta (3 × 8000 tokens × ~4 B) lleva la síntesis a unos USD 0.28 por intento, y el peor caso del ciclo pasa de USD 0.50. No basta con cambiar una constante: hace falta decidir entre (a) acotar la entrada de la síntesis por los `output_tokens` medidos de la Fase 3 (reserva por tokens, no por bytes, solo para ese tramo), (b) un tope de salida menor para la Fase 3 en corridas controladas, o (c) límites de tamaño en los esquemas, lo que requiere CR. Es una decisión del Orquestador o del propietario sobre el anexo p.1. Las pruebas de `tests/unit/test_feat022_llm_ledger.py::test_retry_per_call_is_covered_and_spend_stays_within_reservation` usan salidas pequeñas y no detectan el caso.

### F2 — MEDIA (autorización por corrida)

`find_authorization` (`src/swingpilot/ai/ledger.py:133-137`) acepta un `DEC-NNN*.md` que sea un **enlace simbólico**, incluso a un archivo fuera de `docs/decisions` (reproducido: `DEC-999_link.md` → `/tmp/…/outside.md` autoriza la corrida). Además, `line.strip()` acepta la línea con espacios y CRLF alrededor. El registro de experimentos rechaza ambos casos (`src/swingpilot/research/experiments.py:1201-1215`). Corrección: las mismas reglas (sin enlace simbólico, padre resuelto igual a `docs/decisions`, línea exacta) y una prueba.

### Observaciones

- **O1** — Una reserva sin CLOSE (caída del proceso) sigue comprometida para siempre. Es correcto y conservador, y está verificado tras reabrir el libro. Pero con un peor caso de USD 0.375, una sola caída deja menos de USD 0.125 y bloquea toda corrida posterior, y no hay vía de recuperación (append-only, sin CLI). Conviene documentar un procedimiento antes de la corrida real.
- **O2** — El runner no pasa `on_warning` (`harness/verification/FEAT-022_corrida_real.py:119`): el aviso de USD 0.40 solo quedaría en `llm_ledger_warning` y no se mostraría. Con el peor caso actual (USD 0.375 < 0.40) no salta en la primera corrida.
- **O3** — `--dry-run` escribe el registro de accesos en `var/access_logs/` del repositorio (`FEAT-022_corrida_real.py:55,63`), no en el directorio temporal. No toca el libro ni el presupuesto.
- **O4** — La aclaración del punto 6 dice que el SHA-256 se registra «en el `CycleReport` y en el registro de auditoría del ciclo». La implementación lo deja fuera del EventStore (`src/swingpilot/engines/cycle.py:44-46`): solo consta en `CycleReport.snapshot_binding` y en el JSON de resultados del runner. Hay que alinear el texto o la implementación. Además, la aclaración reinterpreta una decisión del propietario («añadir a `data_refs`»), por lo que conviene su ratificación expresa.
- **O5** — El requisito 1 del runner («QA del libro aprobada») es procedimental; el código no lo comprueba.

## Verificado conforme

| Punto | Evidencia |
|---|---|
| Tope acumulado USD 0.50; aviso 0.40 y bloqueo 0.50 sobre liquidado + reservas abiertas | `ledger.py:154-161, 209-223`; pruebas `::test_warning_at_040_*`, `::test_block_at_050_*`, `::test_cap_is_cumulative_*`. |
| Reserva atómica antes de la Fase 3 | `BEGIN IMMEDIATE` (`ledger.py:205`), `cycle_gate` después de `precheck` (`orchestrator.py:209-211`). Probado por esta QA: 2 hilos con conexiones distintas y 2 **procesos** reservando 0.30 contra 0.50 → uno OK y uno `AI_LEDGER_CAP_REACHED`. |
| Llamada que no cabe en lo que queda | No se envía (`ledger.py:269-270`); visto en F1 (REFUSED, sin gasto). |
| 8000 solo en corridas controladas | `provider.py:73-79`; `cycle.py` (`run_ledger_gated_cycle`); 16000 por defecto sin cambios; `::test_8000_output_cap_applies_only_to_gated_runs`. |
| Salida truncada Fail-Closed | `provider.py:178-179` (`stop_reason ≠ end_turn` → fuera de contrato, 1 reintento, error estructurado); `::test_truncated_output_fails_closed_and_cost_is_settled`. |
| Margen mensual | `budget.py:102-106`, `ledger.py:214-216`, más el tope por llamada. |
| Persistencia tras reinicio y append-only | Reproducido: reserva abierta cuenta tras reabrir; UPDATE y DELETE bloqueados por triggers en `llm_ledger` y `llm_runs`. |
| Autorización de un solo uso; `run_ref` duplicado | `LLM_RUN_ALREADY_USED` (reproducido); sin autorización no se construye el cliente (`cycle.py`, `consume_authorization` primero). |
| Redondeo nano-USD hacia arriba | `to_nano(1e-10) = 1`, `to_nano(0.1) = 100000000` (sin inflar por error de coma flotante). |
| Cero red en rutas por defecto y de fixture; modelos y effort (AC-022-7) | `::test_default_and_gated_paths_make_zero_network_calls`; el dry-run usa Haiku ×3 y Sonnet; `DEFAULT_EFFORT` y `AGENT_MODELS` sin cambios. |
| Runner | Sin `--real/--dry-run` → error de argparse; sin línea AUTORIZA → «NEGADO» (código 2) tanto con `--real` como con `--dry-run`; `--real --out` rechazado. `--dry-run` con decisiones y salida en el scratchpad → PROPOSAL_EMITTED, 4 llamadas, peor caso USD 0.3748682, nada en `var/` real. |
| Integración SNAP-0001 | `tests/integration/test_feat022_cycle_snap0001_train.py`: cargador de desarrollo con recorte a `train_end` y comprobación `open_time < train_end` (`snap0001_train.py:44-47`, test `:98`); sockets bloqueados (`:56-66`); cadena de correlación y causalidad (`:79-89`); `snapshot_binding.manifest_sha256 == load_manifest_with_sha` (`:95-97`). |
| QAC-01 | `tests/unit/test_engines.py:504` (caso `strategy_version`). |
| QAC-07 | `MarketInput.snapshot_manifest_sha256` validado (`common.py:25-34`); `data_refs` con las 4 claves contratadas y validación B.0 (`tests/unit/test_engines.py:701-735`); `engines/schemas.py`, `contracts/` y `implementation/api_contracts.md` sin diff. |

---

## Delta QA — retrabajo de F1, F2 y O1–O4 (2026-12-03)

**Base:** árbol de trabajo actual (sin commit), reconstruido en una copia del scratchpad con `var/snapshots` copiado (solo lectura). Sin llamadas reales, sin gasto, `var/` real intacto (md5 de `var/ai_budget.db` sin cambios: `0b24e641…`).
**Decisiones del Lead aplicadas:** F1 → cota en tokens (`output_tokens` medidos × 1.25 + 2000) solo para las salidas de la Fase 3 embebidas en la síntesis; O4 → aclaración «solo CycleReport», pendiente de confirmación del propietario; O5 aceptada.

### Veredicto delta

**NO CONFORME (retrabajo menor)** por F4 (nuevo, en `release_orphan`). F1 y F2 quedan **resueltos**. F3 (nuevo) es una reserva sobre la solidez de la cota de F1 y se recomienda corregirla junto con F4. O1–O3 están atendidas; O1 lo está con los defectos de F4.

### Ejecución

- `pytest tests/unit tests/security tests/integration`: ver el resultado al pie. Las 2 pruebas de SNAP-0001 y las 40 del libro pasan con los datos copiados (42 passed).
- Regresión de F1: con `synthesis_input_bound` anulado fallan `::test_synthesis_retry_fits_with_three_large_phase3_outputs[28000]` (`AI_FAILED`) y `::test_synthesis_bound_uses_measured_tokens_and_never_exceeds_worst_case_share`. La prueba detecta el defecto.
- Prueba en seco por la ruta real del runner, con instrumentación de cada `try_reserve`: peor caso USD 0.3988682 a 100 velas. Reservas por llamada: 45 854 / 4 770 / 6 394 tokens (Haiku) y 14 505 (síntesis), todas por debajo de su parte del peor caso.
- Caso adversario: las 3 llamadas de la Fase 3 truncadas una vez (8000 de salida), con un reintento válido de unos 28–55 KB, y la síntesis truncada una vez. Resultado: PROPOSAL_EMITTED, con las 8 reservas dentro del ciclo.

### F1 — RESUELTO (con la reserva F3)

Comprobaciones de (1). La entrada de la síntesis serializa con `json.dumps(..., ensure_ascii=False)` (`orchestrator.py:157`), así que no hay expansión `\uXXXX`. Tras `json.loads`, la reserialización solo cambia los separadores (añade un espacio tras `,` y `:`) y normaliza los escapes, que solo pueden encoger. El crecimiento medido en bytes desde JSON compacto:

| Salida | Bytes | Espacios añadidos | Ratio pesimista (+1 token por espacio; 3–4 B/token) |
|---|---|---|---|
| Fixtures (market/macro/strategy) | 81–336 | 7–28 | 1.22–1.35 (lo absorbe el sobre de 2000) |
| Prosa en español ×40 observaciones | 11 812 | 418 | 1.11–1.14 |
| `key_levels` ×1000 números | 8 320 | 1 026 | 1.37–1.49 |
| Lista de 1000 enteros | 3 903 | 1 000 | 1.77–2.03 |

Si el modelo emite el JSON con espacios o con sangría, el crecimiento es ≤ 0. Base: `output_tokens` es una cota válida del texto reembebido (es el mismo texto, e incluye el pensamiento), salvo por el delta de espacios en blanco. El factor 1.25 **no** es una cota universal por salida: lo superan las salidas compactas con muchos números. La cota compuesta sigue siendo superior en la práctica por la holgura: la parte estática a 1 token/byte (≈ 6.5 KB, ≈ 4 300 tokens de holgura), más el margen de petición y los sobres (≈ 6 800). Esa holgura cubre un ratio de hasta ≈ 1.7 con 3 salidas de 8000 tokens.

Comprobaciones de (2), cada reserva por llamada ≤ la reserva del ciclo. Se cumple en todas las rutas probadas:
- El contexto de la Fase 3 es un subconjunto de los payloads de la petición y de la Fase 2; el sobre real (≈ 250 B) es menor que el margen de 2000.
- La parte estática de la síntesis está contenida en los payloads de la Fase 2 más el sobre.
- `t ≤ max_tokens` lo impone la API.
- Si la forma no es la esperada, se usa la cota por bytes y la llamada es REFUSED (Fail-Closed).
- Las llamadas en curso cuentan (`ledger.py:399`).
- Las mediciones de un reintento usan la última liquidación, que es la que se reembebe.

### F2 — RESUELTO

`ledger.py:173-199` aplica las mismas reglas que `experiments.py`: sin enlace simbólico (ni el directorio ni el archivo), padre resuelto igual a `docs/decisions`, UTF-8 y línea exacta con `fullmatch` y sin `strip`. Las pruebas `:374-420` pasan.

### F3 — MEDIA (nuevo): sin respaldo cuando el costo real supera la estimación por llamada

`CycleReservation.settle` (`ledger.py:412-433`) acepta un costo mayor que `est` sin señalarlo. Reproducido con un `usage` sintético (el texto reembebido tokeniza a 2.25 × `output_tokens`):
- `used` = 0.4249 frente a `reserved` = 0.3989;
- `CycleReport.ledger.released_usd` = −0.026 (`cycle.py:605`, sin acotar, a diferencia del CLOSE);
- el aviso de USD 0.40 no saltó, porque solo se evalúa en `reserve_cycle` (`ledger.py:340`).

El ratio es irreal, pero muestra que el tope de USD 0.50 depende ya de una estimación, cuando la cota por bytes anterior era dura. Corrección propuesta:
- cota por salida = `max(1.25·t, t + (bytes(json.dumps(o)) − bytes(compacto(o))))` + sobre, que cubre exactamente los separadores insertados;
- en `settle`, si `cost > est`: registrarlo y evaluar el aviso y el tope;
- acotar `released_usd` en 0.

### F4 — MEDIA (nuevo): ventana y vida de `release_orphan` (`ledger.py:268-316`)

- **a. Sobreliquidación sin límite** (reproducido). La ventana termina en la siguiente RESERVE o en «ahora», y `ai_usage` no distingue las llamadas controladas de las ordinarias (mismos agentes). Una liberación tardía cargó 40 llamadas ordinarias posteriores: RECOVERY de USD 3.20 sobre una reserva de 0.30. Desde ese momento el libro queda bloqueado para siempre (append-only; `AI_LEDGER_CAP_REACHED`).
- **b. Sin comprobación de que el ciclo haya terminado** (reproducido). Se acepta liberar una reserva viva:
  - el ciclo vivo sigue reservando contra su importe en memoria, que ya no cuenta en `committed`, así que un ciclo concurrente puede superar el tope;
  - su `close()` lanza `IntegrityError` (índice único de CLOSE) y el runner cae sin escribir el JSON.
- **c. Subliquidación.** Las llamadas en curso en el momento de la caída (enviadas y cobradas, pero sin fila en `ai_usage`) se liberan: `AIBudget._inflight` solo vive en memoria. Puede llegar a la síntesis entera (≈ USD 0.18). El docstring lo acepta, pero tiene solución barata.
- **d.** El corte en la siguiente RESERVE solo subliquida llamadas que constan en `ai_usage` y no en el libro (caída entre `budget.settle` y `_record_call`). Es despreciable.

Corrección:
- ventana = [RESERVE, RESERVE + `CYCLE_DEADLINE_SECONDS` + `CLIENT_TIMEOUT_SECONDS` + margen];
- negar la liberación antes de ese instante (resuelve a y b);
- persistir una fila por intento antes de enviarlo, para que la recuperación cobre a `est` cada envío sin CALL (resuelve c).
- Abuso: exige la línea del propietario y es de un solo uso; no hay otro vector.

### O2–O4 y runner (4)

- **O2:** `on_warning` en stderr y en `ledger_warnings` (`FEAT-022_corrida_real.py:140-143, 172`). Resuelta.
- **O3:** en seco, el registro de accesos, el libro, el presupuesto, la auditoría y los registros van a un directorio temporal (`:128-131, 147, 152`). Nada se escribe en `var/`. Resuelta.
- **O4:** `CycleReport.snapshot_binding` aparece en el JSON (`:163, 173`). El texto queda pendiente del propietario.
- **Ruta real:**
  - `find_authorization` previa;
  - `consume_authorization` antes de construir el cliente (`cycle.py:579-581`);
  - comprobación de arranque de `.env`;
  - comprobación de secretos en EventStore y en la evidencia;
  - CLOSE en `finally`.
- **Nit:** el modo real escribe `var/feat022_run_exps.jsonl` y `var/feat022_run_models.db` (`:147, 152`); no figuran en la lista de rutas del docstring.

**Resultado de la suite (delta):** 1985 passed, 7 skipped, 0 failed (código 0, 486 s). 5 de las omisiones son las pruebas live opt-in. Las otras 2 son las de SNAP-0001, recogidas antes de copiar `var/snapshots`; en la corrida separada pasan (42 passed). Total equivalente: 1987 passed y 5 skipped, como declara el implementador. Validadores `scripts/validate_{gates,manifest,requirements}.py`: código 0 los tres. `var/` real intacto: no existen `var/llm_run_ledger.db` ni `var/feat022_*`.

## Delta-2 QA — correcciones de F3 y F4 (2026-12-03)

**Base:** árbol de trabajo actual (sin commit), en una copia del scratchpad con `var/snapshots` copiado. Sin red ni gasto. `var/` real intacto: md5 sin cambios (`ai_budget.db` `0b24e641…`) y sin `llm_run_ledger.db` ni `feat022_*`.

### Veredicto delta-2

**CONFORME CON OBSERVACIONES.** F3 y F4 quedan **resueltos**. Sin regresión de F1, F2 ni de lo verificado antes. F5 (nuevo) y O-D2-1 **no bloquean** la corrida real única autorizada. F5 debe corregirse antes de una segunda corrida.

### Ejecución

- Suite `pytest tests/unit tests/security tests/integration`: 1997 passed, 5 skipped (las 5 live opt-in), código 0, 500 s.
- Validadores `scripts/validate_{gates,manifest,requirements}.py`: código 0 los tres.
- Mutación F1 (`synthesis_input_bound` → None): fallan las 3 pruebas de la cota. Siguen detectando el defecto.
- Repros independientes (script del scratchpad, transporte sintético). Resultados abajo.

### F3 — RESUELTO

- **a.** Cota por salida `max(⌈1.25·t⌉, t + separator_bytes)` en `ledger.py:178,182`. `separator_bytes` mide los bytes de separador exactos (1000 para 1000 enteros).
- **b.** Repro: la reserva fue de 0.3989 y la liquidación de 0.245, frente a una estimación de 0.0041.
  - Resultado: fila OVERRUN (`ledger.py:493`) y CLOSE = reserva − usado.
  - Con un sobrecosto que lleva lo comprometido a 0.52: el aviso se dispara una vez (0.52), `cap_reached` = True y el siguiente `try_reserve` → None (`ledger.py:390-402, 445`).
  - La fila OVERRUN no entra en `_committed_nano` (solo cuenta CALL), así que no hay doble conteo.
- **c.** `released_usd` acotado en 0 (`cycle.py:195`).

### F4 — RESUELTO

- **a.** RESERVE con 2 h de antigüedad y 40 llamadas ordinarias recientes: `used` = 0. Nada se atribuye fuera de la ventana (`ledger.py:322`).
- **b.** Liberación dentro de la ventana → `LLM_RESERVATION_MAYBE_LIVE` (`:314-316`).
- **c.** PENDING sin CALL ni VOID: se cobra exactamente su estimación (`:325-329`).
- **Ventana (3):** 300 + 60 + 60 = 420 s, importados de `provider.py:38-39`. El runner usa el mismo `CLIENT_TIMEOUT_SECONDS` (`FEAT-022_corrida_real.py:107`). El plazo del ciclo se calcula después de la reserva (`orchestrator.py:209-213`), y cada intento usa un timeout de `min(60, restante)`. La ventana es por tanto holgada: unos 120 s sobre el fin real del ciclo, que cubren también el timeout de httpx, aplicado por fase y no al total.
- **Salvedad aceptada:** una caída entre `budget.settle` y el CALL del libro cuenta la llamada dos veces (en `ai_usage` y como PENDING). Es conservador: sobrecuenta como mucho una estimación por llamada, puede bloquear antes pero nunca permite gastar de más.

### F5 — MEDIA (nuevo): el VOID oculta un intento que pudo cobrarse

`provider.py:163-172`: ante `APITimeoutError` o `APIConnectionError`, la petición pudo procesarse y cobrarse, pero `release` escribe VOID por 0 (`ledger.py:462-468`). Tampoco queda fila en `ai_usage`.

Repro: dos timeouts dejan `PENDING, VOID, PENDING, VOID, CLOSE`, con `used` = 0, CLOSE = reserva completa y `committed` = 0. Los 2 envíos, por 0.0084 USD, no se cuentan.

No bloquea la corrida única:
- hay como mucho 8 intentos, cada uno ≤ su parte del peor caso;
- el gasto real es ≤ 0.3989 < 0.50 aunque se cobrara cada VOID;
- los VOID quedan visibles para conciliarlos con la consola.

Sí deja de ser sólido el tope acumulado entre corridas. Corrección propuesta:
- en timeout y error de conexión, liquidar a la estimación (CALL `estimated=1` en el libro y en `ai_usage`);
- VOID solo con una respuesta HTTP de error.

El tope mensual tiene el mismo patrón (`AIBudget.release`); es preexistente.

### O-D2-1 — reformateo de números fuera de `separator_bytes`

`json.loads`/`dumps` puede expandir números además de separadores. Ejemplo: `1e9` → `1000000000.0`. Con 1000 valores, el texto pasa de 4012 a 14012 bytes, frente a una cota de 2337 tokens. La llamada no se rechaza; el exceso solo se detecta después, como OVERRUN, con aviso y tope (F3b). Requiere una salida inverosímil.

Mejora barata: cota = t + max(0, bytes(reserializado) − bytes(texto crudo de la salida)), guardando la longitud del texto crudo al liquidar.

## Delta-3 QA — F5 y O-D2-1 (2026-12-03)

**Base:** árbol de trabajo actual (sin commit), en una copia del scratchpad con `var/snapshots` copiado. Sin red ni gasto. `var/` real intacto: md5 de `ai_budget.db` sin cambios (`0b24e641…`); no existen `llm_run_ledger.db` ni `feat022_*`.

### Veredicto delta-3

**CONFORME CON OBSERVACIONES.**
- F5: **CONFORME**. Se cumple la condición de DEC-036 para la corrida única FEAT022-R1.
- O-D2-1: **mejorada, pero la premisa de "cota superior" es falsa** (O-D3-2).
- Ningún bloqueante.

### Ejecución

- Suite `pytest tests/unit tests/security tests/integration`: 2002 passed, 5 skipped (las 5 live opt-in), código 0, 495 s.
- Validadores `scripts/validate_{gates,manifest,requirements}.py`: código 0 los tres.
- Repro independiente de F5: cliente sintético que lanza excepciones reales del SDK (`anthropic` 2.11.0). Libro y `AIBudget` en un directorio temporal, con autorización en un `docs/decisions` temporal.

### F5 — CONFORME

Los dos intentos de cada caso dieron las filas siguientes:

| Caso | Libro | `ai_usage` | `used` | CLOSE |
|---|---|---|---|---|
| `APITimeoutError` ×2 | PENDING, CALL `estimated=1` (×2) | 2 filas `estimated=1` | 0.008405 | reserva − usado |
| `APIConnectionError` ×2 | igual | 2 filas `estimated=1` | 0.008405 | reserva − usado |
| HTTP 500, 503, 529, 504 | PENDING, VOID a 0 | vacía | 0 | reserva completa |
| HTTP 400 | PENDING, VOID a 0, sin reintento | vacía | 0 | reserva completa |

- **(1) Clasificación de 5xx.** `make_status_error` (`anthropic/_error_classes.py:269-275`) asigna todo status ≥ 500 a `InternalServerError` o a una subclase: `OverloadedError` (529), `ServiceUnavailableError` (503), `DeadlineExceededError` (504). Por tanto caen en `_TRANSIENT` → VOID (`provider.py:170`). Que una respuesta HTTP de error no se cobra es correcto para 500, 502, 503 y 529. Excepción: ver O-D3-1 para 504.
- **(2) Retroceso a VOID sin `settle_estimated`.** Aceptable, y en la práctica no se usa: `AIBudget` también implementa `settle_estimated` (`budget.py:164`), y es el presupuesto de `bootstrap.py:59-61`. Ningún presupuesto de `src/` carece del método. El retroceso solo alcanza a dobles de prueba. Además, la corrección cierra también el patrón preexistente del tope mensual que se señaló en delta-2.

### O-D2-1 — `separator_bytes` con el texto original ausente

La pregunta era si la "grafía más corta" acota por arriba el crecimiento. **No.** El texto del modelo puede ser más corto que el valor calculado por `_minimal_json_bytes`:

| Texto del modelo | Crecimiento estimado | Crecimiento real | Causa |
|---|---|---|---|
| `12e-5` | 1 | 2 | No se prueba la mantisa entera |
| `25e-8` | 1 | 2 | Igual (también `123e-7`) |
| `1e400`, `-1e400` | 0 | 3 | ±inf se reserializa como `Infinity` |
| 1000 × `12e-5` | 1999 | 2999 | — |
| 1000 × `1e400` | 999 | 3999 | — |

- **O-D3-2 (baja, no bloquea).** La infraestimación es de como mucho 1 a 3 bytes por número. La cubre en buena parte el factor 1.25·t, y, si se rebasa, F3 la detecta (OVERRUN, aviso, tope). El gasto no queda sin control. Corrección barata, antes de una segunda corrida:
  - añadir a `_float_spellings` las mantisas enteras (`d…de{exp}`);
  - para ±inf/NaN, usar la longitud de `1e400` / `-1e400` (5/6 bytes) o rechazar la salida;
  - o, mejor, guardar la longitud del texto crudo al liquidar y pasarla como `original_bytes`.
- **O-D3-3 (nit).** Un sustituto suelto en una cadena (`"\ud800"`) hace que `separator_bytes` lance `UnicodeEncodeError` dentro de `input_token_bound`. Ocurre antes de `try_reserve`, y el orquestador lo convierte en INTERNAL_ERROR de la síntesis (`orchestrator.py:129`). Es Fail-Closed: cero llamadas y cero gasto.

### O-D3-1 — HTTP 504 (baja, no bloquea)

`DeadlineExceededError` (504) es una respuesta HTTP, pero de una pasarela que agotó su plazo: el backend pudo procesar y cobrar la petición. Hoy se clasifica como VOID. Para la corrida única, el riesgo está acotado por el peor caso (≤ 0.3989 < 0.50). Recomendación: tratar el 504 como timeout (`settle_estimated`).

### Regresión

Ninguna. La suite pasa completa con 5 pruebas más que en delta-2, y los validadores pasan.

El peor caso de USD 0.3988682 no se recalculó de forma independiente. `separator_bytes` solo afecta a la cota de entrada de la síntesis por llamada, no a `worst_case_cycle_usd`, que usa `max_tokens`. Por eso el cambio no altera la cifra.
