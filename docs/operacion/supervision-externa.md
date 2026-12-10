# Supervisión externa de Paper (FEAT-039, WP-9a)

Estado: **implementado; validado parcialmente en Laptop B** (Linux Mint 22.3, systemd 255.4, 2026-12-09; DEC-060).
- `systemd-analyze --user verify` limpio (exit 0) sobre las 3 unidades con rutas ajustadas.
- Temporizador del vigilante: 5 disparos (intervalos 64–70 s) tras fallos con latido ausente.
- La unidad de Paper **solo se verificó**; no se instaló ni arrancó.

**Pendiente antes de G7** (DEC-044 Q64=B): arranque/reinicio y límites del servicio de Paper; comportamiento tras
reinicio o cierre de sesión (linger: `loginctl enable-linger`); estados de latido obsoleto y `STOPPED` en systemd;
versión mínima 245 (solo probado 255).

## Requisitos
- Linux con systemd ≥ 245 (probado el análisis en 259 / Ubuntu 26.04; Mint 21/22 trae ≥ 249) y sesión de usuario
  `systemd --user`. **No requiere entorno gráfico**; para que corra sin sesión abierta: `loginctl enable-linger $USER`.
- Python ≥ 3.12 con el entorno virtual del proyecto (`.venv`); en Laptop A, 3.14. El vigilante usa solo `python3` estándar.
- Sin dependencias nuevas. Sin permisos de administrador (todo es de usuario).

## Ubicaciones (sustituir `SwingPilot` si el repositorio está en otra ruta)
| Elemento | Ruta |
|---|---|
| Unidades | `deploy/systemd/user/` → copiar a `~/.config/systemd/user/` |
| Directorio de datos (modo 0700) | `~/.local/share/swingpilot/paper/` (candado, estados, `heartbeat.json`, `telegram_offset`) |
| Archivo de secretos (modo **0600**) | `~/.config/swingpilot/paper.env` (contiene el token; nunca en la unidad ni en el repositorio) |
| Vigilante | `scripts/heartbeat_watch.py` |

El archivo `telegram_offset` lo escribe el transporte dentro del directorio de datos; no se edita a mano.
La unidad solo lleva la **ruta** del env-file (`--env-file`), nunca el token.

Si el repositorio está en otra ruta, en la copia instalada de `swingpilot-paper.service` hay que cambiar las tres
referencias: `WorkingDirectory`, `ExecStart` y `Environment=PYTHONPATH=` (el paquete vive en `src/`; sin esa variable
el arranque falla con `ModuleNotFoundError`). En `swingpilot-heartbeat-watch.service` cambia la ruta del script en
`ExecStart`; no necesita `PYTHONPATH` (el vigilante usa solo la biblioteca estándar).

## Instalación
```
install -d -m 0700 ~/.local/share/swingpilot/paper ~/.config/swingpilot
install -m 0600 /dev/null ~/.config/swingpilot/paper.env   # luego añadir el token según el formato del transporte
install -d ~/.config/systemd/user
cp deploy/systemd/user/swingpilot-* ~/.config/systemd/user/
# Editar la COPIA en sitio (no drop-in: los marcadores están dentro de ExecStart): sustituir
# CAMBIAR_OWNER_ID / CAMBIAR_CHAT_ID por enteros (el chat puede ser negativo); el CLI sale con 2 si no lo son.
$EDITOR ~/.config/systemd/user/swingpilot-paper.service
systemctl --user daemon-reload
systemctl --user enable --now swingpilot-paper.service swingpilot-heartbeat-watch.timer
```
Deshabilitar: `systemctl --user disable --now swingpilot-paper.service swingpilot-heartbeat-watch.timer`.
Estado: `systemctl --user status swingpilot-paper`, `journalctl --user -u swingpilot-paper`.
(Estos comandos no se han ejecutado tal cual. En B solo se instalaron temporalmente las dos unidades del vigilante, se
arrancó el temporizador sin habilitarlo y se retiraron; el despliegue completo queda para antes de G7.)

## Política de reinicio
- `Restart=on-failure`, `RestartSec=30`, `StartLimitBurst=5` en 600 s: tras 5 arranques fallidos la unidad queda *failed*.
- `RestartPreventExitStatus=2 3`: el CLI sale con 2 (argumentos) o 3 (configuración insuficiente, candado retenido
  `ProcessLockHeld` o reinicios internos de `supervise` agotados); reintentar no lo arregla. Queda caído y el vigilante alerta.
- Una sola instancia: el candado `flock` (`execution/lock.py`) sigue siendo el único guardián de escritura; la unidad
  nunca lanza dos procesos a la vez y un segundo arranque manual falla con `ProcessLockHeld` (salida 3, sin reintento).
- Cada reinicio pasa por la reconciliación de arranque existente. **No hay automatización de `confirm_startup`**: tras un
  reinicio el modo seguro lo confirma el propietario.
- `SIGTERM` (parada de systemd) detiene el proceso sin escribir el latido `STOPPED`; el latido simplemente envejece.

## Vigilante del latido
`heartbeat_watch.py --heartbeat RUTA [--interval 30] [--stale-after 120]`. Salidas: 0 vivo, 1 vencido, 2 uso inválido.
Lo ejecuta `swingpilot-heartbeat-watch.timer` cada 60 s; un código 1 deja el servicio *failed* (visible con
`systemctl --user --failed` y en el journal). Cualquier otro canal de aviso se añade después, fuera de este alcance.
- **Umbral por defecto: 120 s.** Peor caso razonable de un latido a otro: `--interval` 30 s + sondeo Telegram 10 s +
  HTTP 20 s = 60 s, y el umbral debe **superar estrictamente** esa suma (el vigilante se **niega**, salida 2, si
  `--stale-after` ≤ interval + 10 + 20), más el trabajo del ciclo (fuentes públicas, conciliación). Por defecto 120 s.
  Si se cambia `--interval` en la unidad, cambiarlo también en el vigilante y subir el umbral proporcionalmente.
- **Solo vivacidad (D2, decidido):** DEGRADED y SAFE_MODE cuentan como vivo; el estado lo informa Telegram. Cualquier
  parada, incluido un SIGTERM limpio sin latido STOPPED, alerta tras el umbral salvo que también se pare el timer.
  Candidato antes de G7: «DEGRADED durante N chequeos → alerta».
- **Verificado en Laptop B (2026-12-09, systemd 255.4):** el temporizador sigue disparando tras un oneshot fallido.
  **Pendiente (antes de G7):** límite de arranques del servicio de Paper y comportamiento con systemd 245.
- **Fail-Closed:** ausente, ilegible, demasiado grande, JSON inválido, campos faltantes o de tipo erróneo, `NaN`/`Infinity`,
  fecha futura (> 5 s), estado `STOPPED` o edad > umbral cuentan como VENCIDO.
- No imprime el contenido del archivo ni secretos: solo ruta, edad, estado e iteración ya validados.

## Pruebas (Laptop A, simuladas)
`tests/unit/test_supervision.py`: análisis del texto de las unidades y el vigilante contra latidos falsos en directorios
temporales. No se arranca systemd, ni bot, ni red.
