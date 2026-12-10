# DEC-063 — Medición real de frecuencia de USDTMXN

**Fecha:** 2026-12-09 (hora de B; 2026-12-10 UTC)
**Propietario:** Erick Uriel Reyes Gómez
**Origen:** el propietario confirma el directorio `var/fx_frequency/` (en sesión); corrida autorizada por DEC-055.
**Línea base:** `ac58b0b`; DEC-059, DEC-055. **No modifica el contrato ni ningún umbral.**

## Resultado (una corrida en Laptop B, 21:23:37–21:53:45 CST)

- EXIT 0, `stop_reason=duration_reached`: 98 de 120 muestras configuradas (la espera de 15 s se suma a la duración de las peticiones: ciclo medio ≈18,4 s); 392 GET públicos de un tope de 800; sin credenciales.
- Ruta del libro fiscal (velas): 98/98 correctas, 0 fallos; intervalos (n=30) min/mediana/p95/máx = 60 s; fracción obsoleta 0; sin huecos.
- Ruta de la compuerta de riesgo (`/trades`): 98/98 correctas, 0 fallos; intervalos (n=96) min 6.997 s, mediana 18.50 s, p95 29.21 s, máx 35.03 s; fracción obsoleta 0; sin huecos.
- Límites (iguales): 300 s en las tres referencias; ningún límite superado en ninguna ruta.
- Informe: `harness/verification/WP-9a_fx_frequency_20261210T032338273Z.json`, sha256 `f432b9bd941019219f4ef13958ecc2900211d9c4b5a8c5d452701ecda7a9e1c5`.

## Decisión

1. La obligación de FEAT-030/040 de medir la frecuencia queda cumplida con este dato; **no se activa D3** y no se cambia ningún umbral.
2. **Alcance del dato:** una sola ventana de 30 min en un horario; no prueba el comportamiento en otras horas, fines de semana o periodos de baja liquidez. La protección en operación sigue siendo el rechazo Fail-Closed por antigüedad.

## Aplicación

`feature_list.json` v1.52.0, `session-handoff.md`, `progress.md`.
