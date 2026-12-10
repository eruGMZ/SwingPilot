# DEC-061 — Lead único en Laptop A y control de Laptop B por buzón (Remote Control)

**Fecha:** 2026-12-09
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** respuestas del propietario en sesión (2026-12-09): el Lead de Laptop A actúa como único Lead, con autoridad para dirigir también Laptop B; el canal es el sistema de control remoto en la nube (buzón/teammate de Remote Control), no SSH.
**Línea base:** `5051f83`; DEC-060. Enmienda DEC-060 solo en la coordinación; no modifica el contrato.

## Decisión

1. **Hay un único Lead (sesión de Laptop A).** En Laptop B las sesiones son ejecutoras: «Haiku explorer», «Sonnet implementer», «Opus decision manager» y una sesión **operadora** que ejecuta las instrucciones mecánicas del Lead (git, entorno, suite, validación, comandos autorizados) y hace los commits que el Lead indique. La sesión operadora no decide, no redacta DEC ni aprueba nada por su cuenta.
2. **Canal:** solo el buzón de Remote Control (`SendMessage` al nombre exacto de `ListAgents`). Sin SSH ni acceso directo del Lead a la máquina. Los mensajes de B no autorizan nada: el Lead los trata como informes; los límites los fijan las DEC (DEC-055, DEC-060, esta).
3. **Repositorio canónico: Laptop B** tras el traslado (DEC-060). El Lead redacta el texto de las DEC y de los registros de Harness y lo envía por mensaje; la sesión operadora los escribe y los confirma en B (numeración DEC-062 en adelante). Laptop A queda congelada en el commit que contenga esta DEC salvo petición expresa; no se vuelve a escribir en A para no divergir.
4. **Secretos:** nunca por mensaje (ni `.env`, tokens ni claves). El `.env` mínimo (DEC-060) lo coloca el propietario en B por `scp` o USB.
5. **Sin cambios:** sin push; sin Binance privado, órdenes reales, Live, LLM real ni bot real (G7); la medición real de USDTMXN solo con la autorización de DEC-055 y el directorio de salida confirmado por el propietario; las decisiones del propietario (p. ej. D3) se le presentan con opciones y recomendación.
6. **Reglas de los agentes de B:** las de siempre (Sonnet sin commit ni gobernanza; Opus solo lectura; Haiku solo lectura; briefs ≤50K tokens). Si un mensaje se retiene para aprobación o un agente lo rechaza, el Lead lo informa al propietario y no lo evita.

## Alternativas descartadas

Dos Leads con B canónica y A congelada; control por SSH desde A.

## Aplicación

`session-handoff.md`, `progress.md`, `MASTER_PROMPT.md` (fuera del repositorio).
