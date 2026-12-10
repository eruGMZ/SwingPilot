# DEC-060 — Traslado del trabajo a Laptop B y recreación del entorno

**Fecha:** 2026-12-09
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** respuestas del propietario en sesión (2026-12-09): «no hay tiempo» para la medición en Laptop A; pide que la siguiente sesión arranque directamente en Laptop B, lista para recrear el entorno. Interpretación del Lead (a confirmar por el propietario si no es la correcta).
**Línea base:** `16a5ed4`; DEC-044 Q64=B, DEC-054 (D2), DEC-055, DEC-059. **No modifica el contrato.**

## Contexto

WP-9a avanza con FEAT-037..040 DONE. La medición real de USDTMXN (DEC-055) y la validación de FEAT-039 estaban pendientes; DEC-054/Q64=B difería a Laptop B para antes de G7. El propietario dispone de Laptop B (Linux Mint XFCE) y de un bot de Telegram ya creado con su token en el `.env` de Laptop A.

## Decisión

1. **El trabajo continúa en Laptop B.** La medición de 30 min no se ejecuta en Laptop A; se ejecuta en B, con la misma autorización de DEC-055 (red pública de solo lectura, sin credenciales, solo GET, tope de peticiones). El diferimiento de DEC-054 (D2) se adelanta solo en cuanto a **instalar y validar** FEAT-039 en B (`systemd-analyze`, comportamiento del temporizador con un servicio fallido, versión mínima de systemd). **No** se arranca el servicio de Paper con el token real.
2. **El entorno se recrea en B, no se migra tal cual:** el código llega por git (clon desde Laptop A o `git bundle`, sin push a `origin`); `.venv` se reconstruye desde `requirements-dev.lock` y `requirements-dev.constraints.txt` (la verificación original usó Python 3.14.4: comprobar la versión de B y cuadrar antes de dar la suite por válida); `var/` no se migra (estado de desarrollo de A); Paper arranca con un directorio de datos limpio.
3. **`.env` en B:** archivo con permisos 0600, fuera de git, transferido por `scp` o USB. Contenido recomendado: solo `TELEGRAM_BOT_TOKEN`. `BINANCE_API_KEY`, `BINANCE_API_SECRET` y `ANTHROPIC_API_KEY` no se copian salvo decisión expresa del propietario (v1 prohíbe Binance privado y LLM real). La sesión de B confirma el contenido real antes de usarlo, sin imprimir valores.
4. **El bot real sigue reservado a G7** bajo DEC específica: tener el token en B no autoriza ejecutar la CLI de Paper (inicia el sondeo real de Telegram). Nunca dos procesos sobre el mismo token.
5. **Sesiones de agentes:** los agentes «Haiku explorer», «Sonnet implementer» y «Opus decision manager» deben abrirse en B; sin push y sin cambiar las reglas de trabajo.

## Alternativas descartadas

Ejecutar la medición de 30 min en Laptop A antes del traslado; copiar el repositorio, `.venv`, `var/` y el `.env` completo tal cual; usar `origin` como medio de transferencia (requiere push).

## Aplicación

`session-handoff.md` (punto de reanudación en Laptop B), `progress.md`, `MASTER_PROMPT.md` (fuera del repositorio).
