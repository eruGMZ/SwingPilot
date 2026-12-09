# DEC-050 — Parámetros técnicos de reconciliación y recuperación (FEAT-035)

**Fecha:** 2026-12-09
**Propietario:** Erick Uriel Reyes Gómez (autorización vigente: DEC-045; DEC-049)
**Origen:** QA independiente de FEAT-035 (NO CONFORME, 3 GAP-CODE), una corrección y re-verificación focalizada CONFORME («Opus decision manager»); decisiones técnicas conservadoras del Lead.
**Línea base:** `2fd8f35`; contrato v1.14. **No modifica el contrato.**

## Decisión

1. **Eventos de stop faltantes tras una caída:** obligatorios en FEAT-035 (obligación de FEAT-033). Se emiten `STOP_ORDER_PLACED` y `ORDER_SUBMITTED` con `recovered=true`, una sola vez (deduplicados). El campo es aditivo e informativo; el contrato no lo prohíbe.
2. **Reconciliación:** exige un stop propio abierto que cubra la cantidad restante con nivel ≥ el protegido; si no, EXCHANGE_DESYNC y nunca evidencia de éxito.
3. **EXIT_PENDING tras reinicio (CR-005 §B):** venta ejecutada → CLOSED; venta en vuelo → sin segunda venta; venta ausente y precio sobre el stop → POSITION_OPEN con stop verificado y aviso al propietario si la salida era manual (coincidencia por prefijo «salida manual»).
4. **Identificador de cliente:** se reutiliza solo si la intención nunca llegó al exchange; nuevo tras rechazo definitivo.
5. **Exclusión mutua:** RLock en `ProtectionEngine._guarded` y en `RecoveryEngine`; el almacén SQLite sigue ligado a un hilo (proceso y hilo únicos).

## Obligaciones diferidas (FEAT-036 / IMPL-6)

`confirm_startup` solo tras completar la reconciliación de arranque; `_rejected` solo en memoria; reutilización por forma e invisibilidad del exchange real (IMPL-6); envolver `_unprotected()` en try (fallo → desprotegido); eliminar o documentar la rama EXIT_PENDING + stop activo + MARKET ausente (`protection.py:192`); llamar `on_exit_filled` solo si `_run` devolvió EXITED (evita alertas repetidas); `adjust_stop` bajo `_mutex`; constante compartida `MANUAL_EXIT_PREFIX`; las rutas de Telegram en el hilo del almacén; composición de `before_cycle`/`after_cycle`.

## Alternativas descartadas

- Aplazar los eventos de stop a FEAT-036; persistir `_rejected`; cambiar el almacén a multihilo.

## Aplicación

`src/swingpilot/execution/{recovery,protection,engine}.py`, `src/swingpilot/operations/{store,service}.py`, `src/swingpilot/paper/exchange.py`.
