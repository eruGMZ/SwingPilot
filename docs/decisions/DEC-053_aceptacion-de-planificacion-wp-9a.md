# DEC-053 — Aceptación del alcance de planificación de WP-9a «Paper operable»

**Fecha:** 2026-12-09
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** respuesta del propietario en sesión (2026-12-09) a la propuesta del Lead: «Accept planning scope».
**Línea base:** `0ec2217`; contrato v1.14; DEC-028, DEC-038, DEC-044, DEC-052. **No modifica el contrato.**

## Contexto

DEC-052 creó WP-9a antes de G5 y dejó pendiente que el propietario aceptara su alcance y que se aprobara un plan. El `gate_status.json` registraba G4 solo hasta IMPL-4.

## Decisión

1. **Se acepta solo la planificación de WP-9a:** CLI y punto de entrada Paper; intake y transporte de Telegram; supervisión externa y Laptop B; origen de configuración del EvidenceProvider; medición de frecuencia de USDTMXN; corrida de humo con fuentes públicas; re-ejecución de pruebas SINTÉTICO dependientes de esas fuentes.
2. **No autoriza** implementación, acceso a red, bot real de Telegram, Binance privado, órdenes reales ni Live. Cada uso de red o de bot real requiere su propia DEC y estar incluido en el plan aprobado.
3. Las decisiones técnicas abiertas llegan al propietario con opciones y recomendación; el plan requiere aprobación explícita antes de implementar.
4. **G4 reconciliado:** `harness/gates/gate_status.json` v0.4.0 registra el alcance IMPL-1..5 (PASS CON OBSERVACIONES, DEC-052).

## Alternativas descartadas

Aceptar con alcance reducido (no solicitado); no aceptar y esperar.

## Aplicación

`harness/plans/WP-9a_plan.md` (borrador), `session-handoff.md`, `progress.md`, `harness/gates/gate_status.json`.
