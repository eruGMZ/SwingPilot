# DEC-046 — Validación de precio y cantidad al enviar la entrada (precisa DEC-044 Q61)

**Fecha:** 2026-12-08
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** respuestas del propietario en sesión (2026-12-08) sobre la zona de entrada de FEAT-032 (respuesta redactada por el propietario) y sobre la cantidad cuando el precio supera el autorizado («Send less»).
**Línea base:** `1e0e568`; contrato v1.14; DEC-044 Q61. **No modifica el contrato.**

## Contexto

DEC-044 Q61 exige comprobar al enviar la tolerancia de 0.5 % y la zona de entrada. La estrategia piloto declara una zona de un solo precio (`min = max`). Además, la puerta de ejecución limita la pérdida hasta el stop a la autorizada, por lo que la cantidad completa se rechaza cuando el precio supera el autorizado.

## Decisión

1. **Doble validación obligatoria** sobre el precio estimado de ejecución (precio de mercado con el slippage adverso): (a) dentro de la zona de la estrategia ampliada en cada extremo por una tolerancia configurable de 0.5 %; (b) a no más de 0.5 % del precio autorizado por el propietario. Si cualquiera falla, la orden no se envía.
2. La autorización no puede modificarse ni renovarse automáticamente.
3. Tras la ejecución se verifican el precio medio de ejecución y los costos reales contra lo autorizado.
4. Si el precio estimado supera el autorizado, **la cantidad se reduce** para que la pérdida hasta el stop no exceda la autorizada; la autorización fija un máximo y no cambia. Si la cantidad reducida no cumple los filtros del instrumento, no se envía.

## Aplicación técnica (Lead)

- **Cantidad (punto 4):** la pérdida autorizada ya incluye la reserva de slippage de entrada (REQ-G-015, término `S`). Para no descontarla dos veces, la reducción se calcula con el precio de mercado frente al precio autorizado, `q × (precio − stop) ≤ qmax × (autorizado − stop)`: solo se reduce cuando el precio de mercado supera el autorizado, y la pérdida estimada, con el slippage contado una vez, no excede la autorizada. Las dos validaciones del punto 1 siguen usando el precio estimado.

- La comprobación de la puerta sobre el precio de mercado se mantiene.
- Un fallo de las validaciones deja la autorización `INVALIDATED`; un precio ausente o vencido no envía y la autorización conserva su vigencia (transitorio).
- La tolerancia de zona vale 0.5 % por defecto y no admite un valor mayor sin una nueva decisión.
- Una desviación detectada tras la ejecución se audita y se avisa; no vende ni bloquea automáticamente. Si esa auditoría no puede escribirse, es un problema de integridad: se avisa y se activa MANUAL_REVIEW (solo bloquea entradas nuevas).
- Una propuesta sin `entry_zone` no se envía y queda `INVALIDATED` (defecto permanente).

## Alternativas descartadas

- Comprobar solo la tolerancia; exigir la zona estricta; bloquear la orden cuando el precio supera el autorizado.

## Consecuencia

Algunas entradas en el límite que el backtest habría tomado pueden no ejecutarse. No cambia el criterio de salida de IMPL-5 ni G7.
