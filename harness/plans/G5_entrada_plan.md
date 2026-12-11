# Entrada de G5: condiciones 3 y 4 de DEC-066 — Plan

**Estado:** APROBADO (DEC-069, 2026-12-10). FEAT-044 DONE (DEC-071); corrida ejecutada (G5_entrada_corrida.md).
**Autoriza (DEC-069):** FEAT-044 y su corrida con GET públicos de solo lectura. **No autoriza:** LLM, bot real, credenciales, Binance privado, órdenes reales ni Live.

## 1. Hechos del código (leídos, no reproducidos)

1. `paper run` construye siempre el transporte real de Telegram: la corrida con Telegram local necesita un lanzador.
2. Sin `decision_cycle` (sin LLM) no hay propuestas. No hay estrategia aprobada ni comando del bot que abra una posición.
3. `initialize_paper_account` solo se llama desde la herramienta de humo: `paper run` sobre un directorio nuevo no inicializa la cuenta simulada.

## 2. FEAT-044 (por registrar al aprobar): lanzador E2E de Paper

- AC-044-1 `scripts/paper_e2e.py` compone `build_paper_runtime` con fuentes públicas reales tras la guarda GET de solo lectura y `HttpTelegramTransport` con token ficticio contra un servidor en 127.0.0.1. Exige `--allow-network`, no lee `.env` y falla si el destino de Telegram no es local.
- AC-044-2 Inicializa la cuenta simulada de forma idempotente. Escribe solo dentro de sus directorios de datos y salida.
- AC-044-3 Informe JSON: inicio, fin, iteraciones, latidos, velas cerradas observadas, errores, número de GET, reinicios y clasificación por elemento.
- AC-044-4 Detención y relanzamiento sobre el mismo directorio: reconciliación de arranque y modo seguro hasta `/confirm_startup` por el Telegram local.
- AC-044-5 Posición de prueba (solo si se aprueba P3).
- AC-044-6 Pruebas sin red externa; `tests/security` y suite completa.

Ciclo: Sonnet implementa, Opus revisa en solo lectura, una ronda de corrección, suite completa en B, registro y commit sin push.

## 3. Corrida (condición 3)

En B, directorio de datos nuevo fuera del repo, supervisada por la operadora en segundo plano. Un reinicio controlado a mitad de la corrida, con posición abierta si la hay. Éxito: sin terminación inesperada, latido continuo, reconciliaciones correctas, cero peticiones fuera de la lista permitida y ninguna orden real.

## 4. Evidencia (condición 4, DEC-068)

| Elemento | Tratamiento |
|---|---|
| TC-RM-10 | SINTÉTICO; no se generan pérdidas artificiales |
| Bloqueo mensual del 5 % | SINTÉTICO; ídem |
| Recuperación | Reinicio controlado durante la corrida. Sin posición abierta, se declara parcial |
| Stops | Intento con precios reales sobre una posición de prueba. Si no se dispara o el flujo no lo permite, se declara no obtenible antes de v1 y se conserva la evidencia sintética |

La corrida completa se clasifica SINTÉTICO (Telegram local y propuesta inyectada) con datos de mercado reales; no se rotula COMPLETO.

## 5. Decisiones pendientes para aprobar el plan

- **P1 Duración:** 6 h (recomendado; incluye al menos un cierre H4) o 24 h (incluye el cambio de día).
- **P2 Red:** autorizar GET públicos de solo lectura para FEAT-044 y su corrida (DEC-055 cubría FEAT-040..042).
- **P3 Posición de prueba:** inyectar un mensaje `TRADE_PROPOSAL` en `production.process_proposal`, de modo que pasen intactos el Risk Manager, la aprobación del propietario por Telegram local y la puerta de ejecución; solo el origen de la propuesta es sintético. Stop según las reglas normales, sin ajustarlo para forzar el disparo y sin cambiar límites. Recomendación: aprobar. Si se rechaza, los stops se declaran no obtenibles.
- **P4 Cuenta sin inicializar en `paper run`:** corregirlo en FEAT-044 (recomendado: es necesario para operar antes de G7) o dejarlo solo en el lanzador y registrarlo como pendiente.

## 6. Respuestas del propietario (DEC-069)

P1: 6 h. P2: autorizada. P3: aprobada; la aprobación de la propuesta la simula el lanzador. P4: corregir en FEAT-044. Condición 4: según la sección 4.
DEC-070: Risk Analyst falso SINTÉTICO, excepción única a Q58 (SINTETICO-G5-P3), stop 2 % y objetivo 4 %.
