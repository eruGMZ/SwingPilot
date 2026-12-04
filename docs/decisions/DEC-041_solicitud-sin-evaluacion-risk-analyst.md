# DEC-041 — Solicitud de autorización sin evaluación del Risk Analyst

**Fecha:** 2026-12-03
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** respuesta del propietario en sesión (2026-12-03) a la pregunta P1 del informe de implementación de FEAT-027: «Block the request».
**Línea base:** `cd95d26`; contrato v1.14; DEC-038..040. **No modifica el contrato.**

## Contexto

AC-027-1, TC-FLOW-003 y architecture.md §3.6 describen la solicitud por Telegram con la evaluación del Risk Analyst y sus desacuerdos, pero ninguna regla del contrato fija qué ocurre si esa evaluación falta. La QA independiente confirma que es un vacío del contrato, no una contradicción.

## Decisión

1. **Fail-Closed:** no se envía ninguna solicitud de autorización sin una evaluación del Risk Analyst presente y bien formada.
2. La operación pasa de `RISK_APPROVED` a `INVALIDATED` (transición listada en REQ-G-037), con motivo «evaluación del Risk Analyst no disponible» y aviso al propietario, **sin** MANUAL_REVIEW.
3. La ausencia de la síntesis no bloquea: se muestra como «NO DISPONIBLE» y nunca se presenta como consenso (TC-AC-06).

## Alternativa descartada

Enviar la solicitud con la evaluación marcada «NO DISPONIBLE»: el propietario decidiría con menos información que la que exige el flujo de la Fase 5.

## Aplicación

FEAT-027 (`src/swingpilot/telegram/`); el cableado de la consulta de la evaluación (`analysis_lookup`) es de FEAT-028.
