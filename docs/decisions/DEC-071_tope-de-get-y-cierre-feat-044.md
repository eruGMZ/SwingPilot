# DEC-071 — Tope de GET del lanzador E2E y cierre de FEAT-044

**Fecha:** 2026-12-10
**Propietario:** Erick Uriel Reyes Gómez (punto 1)
**Origen:** QA de Opus (GAP-CODE-1) y respuesta del propietario a la pregunta del Lead; puntos 2 y 3, parámetros técnicos del Lead.
**Línea base:** `55107ba`

## Contexto
El lanzador sobrescribía el tope de la guarda GET y permitía 21 920 peticiones por lanzamiento de 3 h; DEC-059 fija un tope duro de 2000 para la herramienta de medición.

## Decisión
1. Tope del lanzador: 12 GET por iteración + 200, máximo 4520 por lanzamiento (3 h a 30 s), validado en el constructor; el CLI rechaza lo que lo exceda. Los topes de las demás guardas no cambian.
2. Se aceptan: inyección opcional con `--inject-proposal`; órdenes del propietario ficticio por `telegram_commands.txt`; retirada de variables de proxy también para los GET de mercado; contadores y marca de inyección en `e2e_state.json`; contadores del informe por lanzamiento (se suman al redactar la evidencia); tras `kill -9` el informe queda con `finished=false`.
3. Margen: con posición abierta se midieron sin red unos 8,4 GET por iteración. Si se alcanza el tope, las lecturas se detienen (Fail-Closed), `requests.cap_hit` queda en true y el tramo se repite.

## Alternativas descartadas
Mantener 2000; dejar 21 920.

## Aplicación
FEAT-044 DONE. La corrida de 6 h (condición 3 de DEC-066) sigue pendiente.
