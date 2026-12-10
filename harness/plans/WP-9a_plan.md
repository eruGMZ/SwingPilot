# WP-9a «Paper operable» — Plan

**Estado:** CERRADO (DEC-066, 2026-12-10). Antes: APROBADO rev. 2 e inicio autorizado (DEC-055, 2026-12-09). Redacción autorizada por DEC-053; respuestas D1/D2/D4 en DEC-054 (2026-12-09).
**Autorizado (DEC-055):** implementación y red pública de solo lectura para FEAT-040..042.
**No autoriza:** bot real de Telegram, Binance privado, órdenes reales ni Live.
**Fuente:** DEC-038 Q51/Q54, DEC-044 Q64=B, DEC-045, DEC-051, DEC-052; obligaciones «WP-9a» de `feature_list.json`; mapa de costuras del explorador (2026-12-09).
**Criterio de salida:** Paper operable de extremo a extremo con un proceso continuo, entrada real de Telegram, configuración del EvidenceProvider, frecuencia de USDTMXN medida y corrida de humo con fuentes públicas reales; pruebas SINTÉTICO dependientes re-ejecutadas o re-clasificadas honestamente. Después: G5, G6, G7.

## 1. Estado al redactar el plan (histórico; superado por FEAT-037..042)

| Elemento | Estado | Referencia |
|---|---|---|
| CLI Paper | Falta; `main()` solo lanza SystemExit | `engines/paper_runner.py:324-326` |
| Punto de entrada programático | `build_paper_runtime` + `supervise` | `paper_runner.py:215`, `:292` |
| Transporte Telegram | `HttpTelegramTransport` sin `get_updates` | `telegram/transport.py:41,98,104` |
| Supervisión | En proceso (5 reinicios, backoff), lock fcntl, latido | `paper_runner.py:292-321`, `execution/lock.py` |
| Supervisor externo / Laptop B | No existe | DEC-044 Q64=B |
| EvidenceProvider | Parámetro `None` → ET-10 INDETERMINABLE | `paper_runner.py:220`, `engines/strategy.py:308` |
| Frecuencia USDTMXN | Supuesta (5 min), no medida | `market_data/public_sources.py:118-152` |

## 2. Decisiones técnicas del Lead (conservadoras; se registran en la DEC de cada FEAT)

1. **Intake de Telegram por long polling (`getUpdates`)**, sin puerto entrante ni webhook. El `offset` se persiste tras procesar; el backend sigue verificando propietario, estado y vigencia (Telegram nunca es autoridad); el token no aparece en logs, eventos, repr ni trazas.
2. **Configuración del EvidenceProvider** por archivo JSON cuya ruta se pasa con `--evidence-config`; rutas absolutas validadas por la dataclass existente; archivo ausente, ilegible o inválido → `None` → ET-10 INDETERMINABLE (Fail-Closed). Sin variables de entorno ni valores por defecto.
3. **CLI Paper** (`python -m swingpilot paper run`): exige `run_mode=PAPER` y `audit_store` (el `authorization_id` es por aprobación de riesgo, no un argumento de la CLI); sin `--evidence-config` arranca y falla cerrado en ET-10; no existe subcomando que seleccione fixtures ni Live.
4. **La frecuencia de USDTMXN se mide antes de fijar parámetros**; el resultado se registra como dato y no cambia el máximo de 5 min sin decisión del propietario (ver D3).
5. **Clasificación honesta:** una prueba pasa a COMPLETO solo si ninguna fuente se sustituye; las que sigan usando dobles se mantienen SINTÉTICO con la razón y la autorización que falta.
6. Revisar `contextlib.suppress` en `recovery._finish` (nota del handoff): si la activación de EXCHANGE_DESYNC falla, debe quedar causa de bloqueo explícita.

## 3. Alcance propuesto (FEAT-037..042, en orden)

| FEAT | Contenido | Red / bot real |
|---|---|---|
| FEAT-037 | CLI Paper + carga de `--evidence-config` + cierre de la nota de `recovery._finish`. | No |
| FEAT-038 | `get_updates` en `HttpTelegramTransport` (long polling, offset persistido, sanitización del token), probado con servidor HTTP local falso. | No |
| FEAT-039 | Supervisión externa: unidad de servicio y script de vigilancia del latido (según D2: compatible con Linux Mint XFCE, sin entorno gráfico), probados en Laptop A con proceso simulado. | No |
| FEAT-040 | Medición de frecuencia USDTMXN: herramienta de solo lectura con informe versionado. Implementación sin red; ejecución real bajo la DEC de D1 tras aprobar el plan. | Sí, pública, solo lectura |
| FEAT-041 | Corrida de humo con fuentes públicas reales (precio, FX, filtros) sobre Paper. | Sí, pública (D1) |
| FEAT-042 | Re-ejecución de pruebas SINTÉTICO: `test_risk_audit` (TC-RM-01/08/10), `test_execution_stops` (TC-STOP-001..012), `test_execution_exits` (TC-STOP-010), `test_execution_recovery`, `test_feat036_paper_cycle`, `test_feat036_real_account`, `test_feat028_cycle`; matriz TC-RM actualizada. Telegram solo con servidor HTTP local simulado (D4). | Pública (D1); sin bot real |

FEAT-037..039 no necesitan red ni bot; pueden ejecutarse tras aprobar el plan. FEAT-040..042 requerían la aprobación del plan, dada en DEC-055. AC-042-1 fue enmendado por DEC-065. LLM real sigue prohibido (DEC-045, Q54).

## 4. Decisiones del propietario (DEC-054)

- **D1 — Red pública de solo lectura:** una sola DEC acompaña la aprobación del plan y autoriza fuentes públicas de solo lectura (precio, FX, filtros de Binance; sin credenciales) para FEAT-040..042. **Surte efecto solo cuando el propietario apruebe este plan.** Siguen excluidos Binance privado, órdenes reales, LLM real y bot real.
- **D2 — FEAT-039:** se implementa en WP-9a con Laptop A (Ubuntu 26.04) como entorno de desarrollo y pruebas locales/simuladas. Debe ser compatible con Laptop B (Linux Mint XFCE): sin dependencias del entorno gráfico; requisitos del sistema, versiones y permisos documentados. El despliegue y la validación operativa en Laptop B se difieren a antes de G7 (DEC-044 Q64=B); WP-9a no requiere acceso a Laptop B.
- **D3 — Frecuencia USDTMXN incumplida:** pendiente; se decide con el dato medido (ampliar máximo, cambiar de fuente o bloquear entradas).
- **D4 — Bot real de Telegram:** el bot y sus credenciales ya existen en el entorno; deben permanecer protegidos y fuera del control de versiones. En WP-9a, FEAT-042 usa un servidor HTTP local simulado y no invoca el bot real. El uso del bot real se reserva para G7 bajo DEC específica. No autoriza trading ni modifica la autoridad del backend.

## 5. Reglas de ejecución

Ciclo por FEAT: Sonnet implementa → Opus revisa (solo lectura) → una ronda de corrección → el Lead ejecuta la suite completa (`.venv/bin/python -m pytest`) → registro y commit; sin push. Briefs ≤50K tokens. Las pruebas que usen red o bot real se marcan opt-in, saltadas por defecto.
