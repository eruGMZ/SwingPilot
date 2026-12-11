# Entrada de G5 — Evidencia de la corrida continua (DEC-066 condiciones 3 y 4)

**Fecha:** 2026-12-10 / 2026-12-11 UTC. **Equipo:** Laptop B. **HEAD:** `9973d69`.
**Autorización:** DEC-069, DEC-070, DEC-071. **Clasificación: SINTÉTICO** (mercado y FX reales por GET públicos; Telegram, propietario, aprobación, Risk Analyst, propuesta, cuenta y exchange sustituidos).

## Corrida
Dos lanzamientos de 3 h de `scripts/paper_e2e.py` con un reinicio controlado (unos 25 s entre procesos).

| | Lanzamiento 1 | Lanzamiento 2 |
|---|---|---|
| Intervalo UTC | 20:20:23–23:20:23 | 23:20:48–02:20:48 |
| Salida / resultado | 0 / `stopped:duration` | 0 / `stopped:duration` |
| Iteraciones | 300 | 300 |
| GET (tope 4520) | 2728, sin tope | 2702, sin tope |
| Errores / reinicios internos | 0 / 0 | 0 / 0 |
| Fallos de reconciliación | 0 | 0 |

Informes: `harness/verification/G5_paper_e2e_20261210T202023443460Z.json` (sha256 `0f887c7b…b09a`) y `harness/verification/G5_paper_e2e_20261210T232048188334Z.json` (sha256 `a0f0ef65…8e74`). Datos y logs completos: `/home/erick-pc/.local/share/swingpilot-g5/run-20261210/` en Laptop B.

Operadora: 0 líneas ERROR/WARNING/Traceback en los logs; 0 apariciones del token ficticio en salida y logs.

## Condición 3: criterios de la sección 3 del plan — CUMPLIDOS
Dictamen de solo lectura de Opus (sesión de producción), sin GAP-CODE:
- Sin terminación inesperada. Latido continuo (hueco máximo entre iteraciones: 48,7 s y 36,5 s; reinicio: 48,3 s).
- Reconciliación correcta con posición abierta; sin órdenes, intenciones ni ejecuciones nuevas tras el reinicio.
- Entrada ejecutada una vez (0,00196 BTC a 47600,01246) y OCO simulada viva: stop 46602,16 y objetivo 49455,35.
- Ninguna orden real. Las peticiones fuera de la lista permitida solo se verificaron con los campos del informe (`blocked_http_code` nulo, 0 errores), no de forma independiente.

## Condición 4 (DEC-069 punto 6)
| Elemento | Resultado |
|---|---|
| TC-RM-10 | No obtenible con fuente real antes de v1; evidencia SINTÉTICA |
| Bloqueo mensual del 5 % | Ídem |
| Recuperación | Obtenida: reinicio controlado con posición abierta (exchange simulado) |
| Stops | No se dispararon: no obtenibles antes de v1; evidencia SINTÉTICA |

## Observaciones (no bloquean)
- Los eventos de orden, ejecución, stop y reconciliación están en `messages.db`; `audit.db` solo contiene los del Risk Manager.
- No hay aviso de Telegram al abrirse la posición (contrato silente).
- El Fiscal Ledger de Paper escribe al salir: sin filas con la posición abierta (contrato silente sobre el momento).
- `exit_mechanism` describe solo el stop aunque el objetivo también está activo.
- `safe_mode_released_utc` refleja el primer latido posterior, no el instante de la confirmación.
- `e2e_state.json` conserva `injection.state=AWAITING_AUTH`; el informe dice POSITION_OPEN.
- No demuestra nada sobre LLM real, bot real, Binance privado ni Live.

## Estado
Condiciones 1 a 4 de DEC-066 cumplidas. G5 sigue PENDING hasta su evaluación.
