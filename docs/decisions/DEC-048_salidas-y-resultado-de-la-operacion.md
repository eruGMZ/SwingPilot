# DEC-048 — Parámetros técnicos de salidas y resultado (FEAT-034)

**Fecha:** 2026-12-09
**Propietario:** Erick Uriel Reyes Gómez (autorización vigente: DEC-045; Q66 de DEC-044)
**Origen:** QA independiente de FEAT-034 («Opus decision manager») y decisiones técnicas conservadoras del Lead; no hay decisión nueva del propietario.
**Línea base:** `7cffd27`; contrato v1.14. **No modifica el contrato.**

## Contexto

La QA no encontró GAP-CODE bloqueante. El contrato es silente en tres puntos menores; el Lead los resolvió con la opción técnica conservadora.

## Decisión

1. **Salida manual por Telegram (Q66):** comando `/exit <operation_id>` más botón de confirmación; el backend verifica propietario, estado POSITION_OPEN y vigencia (`AUTH_VALIDITY`, 30 min) en ambos pasos; confirmación de un solo uso y en memoria (un reinicio la invalida: fail-closed).
2. **`on_equity_update` (D1):** se llama en el cierre y tras cada entrada ejecutada (gancho opcional `on_equity_changed`). FEAT-035 añade la llamada periódica y el gancho será obligatorio al cablear.
3. **`STRATEGY_EXIT_SIGNAL` (B.5):** el contrato no exige comprobar estrategia ni frescura; no se añade. Una señal para una operación desconocida o fuera de POSITION_OPEN se rechaza con aviso, sin vender.
4. **Cierre solo con todos los fills en el Fiscal Ledger:** la operación permanece EXIT_PENDING hasta entonces (fail-closed).
5. **Conteo del trade por operación:** si la apertura nunca se registró, se avisa («NO contada») y la operación se cierra igualmente, porque la venta real ya está en el ledger.
6. **Aceptado para Paper:** fills múltiples no soportados por el ledger (alerta, queda EXIT_PENDING); intención de salida perdida tras venta voluntaria fallida (aviso visible, `/exit` repetible).

## Alternativas descartadas

- Actualizar equity en cada fill parcial; validar estrategia/frescura de la señal; mantener EXIT_PENDING cuando falta el conteo; persistir confirmaciones.

## Aplicación

`src/swingpilot/execution/{exits,protection,engine}.py`, `src/swingpilot/telegram/bot.py`. Obligaciones para FEAT-035/036 en `feature_list.json` v1.42.0: bucle de reintento de `on_exit_filled` y `ensure_protected`, llamada periódica de equity, exclusividad de un solo hilo o cerrojo en `_guarded`, y cableado de `ExitEngine`, bot y `on_equity_changed` en la raíz de composición (FEAT-036).
