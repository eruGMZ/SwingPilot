"""Transporte de Telegram (FEAT-027; DEC-038 Q51; REQ-G-033).

`TelegramTransport` es la interfaz abstracta que usa el bot. Las pruebas usan un transporte falso.
`HttpTelegramTransport` es el cliente real (solo biblioteca estándar, `urllib`): **no se usa en
pruebas ni en ninguna ruta predeterminada**. Una prueba de humo con el bot real exige una línea
de DEC específica (DEC-038 Q51); hoy no existe, de modo que nada lo construye.

El token es un `Secret` (security/credentials.py) leído de `.env` vía `CredentialVault`
(ámbito `telegram_bot`); nunca
aparece en repr, excepciones, registros ni eventos (TC-SEC-006).
"""
from __future__ import annotations

import json
import logging
import os
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Protocol

from swingpilot.http_no_redirect import open_no_redirect
from swingpilot.security.credentials import CredentialVault, Secret

API_BASE = "https://api.telegram.org"
POLL_TIMEOUT = 10                                    # s de long polling (el sondeo bloquea el ciclo); HTTP = +10 s = 20 s
ALLOWED_UPDATES = ["message", "callback_query"]      # lo único que trata bot.handle_update
_log = logging.getLogger(__name__)


class TransportError(RuntimeError):
    """Fallo de envío. El mensaje nunca contiene el token."""


class TelegramTransport(Protocol):
    def send_message(self, chat_id: str, text: str, buttons: list[tuple[str, str]] | None = None) -> str:
        """Envía `text` con botones opcionales [(etiqueta, callback_data)]; devuelve el message_id."""

    def disable_buttons(self, chat_id: str, message_id: str) -> None:
        """Retira los botones de un mensaje (solicitud vencida o ya resuelta)."""

    def get_updates(self) -> Iterator[dict] | list[dict]:
        """Actualizaciones nuevas de la Bot API (el transporte lleva su propio offset). Opcional: el
        runner solo hace sondeo si el transporte lo ofrece. `HttpTelegramTransport` devuelve un
        iterador perezoso: el offset de cada actualización se confirma al pedir la siguiente (o al
        agotarse), es decir, solo después de que el consumidor la procesó (FEAT-038)."""


class HttpTelegramTransport:
    """Cliente HTTP real de la Bot API. Sin dependencias nuevas. No se ejercita en pruebas."""

    __slots__ = ("_token", "_timeout", "_offset_path", "_offset", "_loaded", "_alert", "_persist_alerted")

    def __init__(self, token: Secret, *, timeout: float = 10.0, offset_path: Path | str | None = None):
        if type(token) is not Secret:
            raise TypeError("el token debe ser un Secret de CredentialVault")
        self._token, self._timeout = token, timeout
        # Sin `offset_path` el offset vive solo en memoria (no sobrevive a reinicios).
        self._offset_path = Path(offset_path) if offset_path is not None else None
        self._offset, self._loaded = None, self._offset_path is None
        self._alert, self._persist_alerted = None, False

    @classmethod
    def from_vault(cls, vault: CredentialVault, **kw) -> "HttpTelegramTransport":
        # El nombre de la variable solo vive en security/credentials.py: el ámbito "telegram_bot"
        # contiene exactamente un secreto, el token del bot.
        scope = vault.for_component("telegram_bot")
        if len(scope) != 1:
            raise TypeError("el ámbito telegram_bot debe contener solo el token")
        return cls(next(iter(scope.values())), **kw)

    def __repr__(self) -> str:
        return "HttpTelegramTransport(token=***)"

    __str__ = __repr__

    def __reduce__(self):
        raise TypeError("HttpTelegramTransport no es serializable")

    def _call(self, method: str, body: dict, *, timeout: float | None = None) -> dict:
        # El cuerpo se serializa antes de construir la URL: un error de serialización no deja el
        # token en las variables locales. url/req se borran en `finally`, también en rutas no
        # capturadas (BaseException), y se relanza fuera de todo except, sin traza interna.
        payload = json.dumps(body).encode()
        url = req = None
        failure, escaped, data = None, None, None
        try:
            url = f"{API_BASE}/bot{self._token.reveal()}/{method}"
            req = urllib.request.Request(url, data=payload, method="POST",
                                         headers={"Content-Type": "application/json"})
            with open_no_redirect(req, timeout=self._timeout if timeout is None else timeout) as resp:   # 3xx → HTTPError
                data = json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            failure = f"HTTP {exc.code}"
        except Exception as exc:                                  # noqa: BLE001
            failure = type(exc).__name__
        except BaseException as exc:                              # KeyboardInterrupt, SystemExit…
            escaped = (type(exc), tuple(a for a in exc.args if type(a) is int))   # solo códigos
        finally:
            del url, req
        if escaped is not None:
            raise escaped[0](*escaped[1]) from None   # instancia nueva: sin texto, traza ni contexto
        if failure is not None:
            # Se lanza fuera del except: ni la causa ni el contexto conservan la URL con el token.
            raise TransportError(f"Telegram {method}: {failure}")
        if not isinstance(data, dict) or data.get("ok") is not True:
            raise TransportError(f"Telegram {method}: respuesta no correcta")
        return data["result"]

    def send_message(self, chat_id: str, text: str, buttons: list[tuple[str, str]] | None = None) -> str:
        body = {"chat_id": chat_id, "text": text}
        if buttons:
            body["reply_markup"] = {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in buttons]]}
        return str(self._call("sendMessage", body)["message_id"])

    def disable_buttons(self, chat_id: str, message_id: str) -> None:
        self._call("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": int(message_id),
                                              "reply_markup": {"inline_keyboard": []}})

    # ------------------------------------------------------------------ intake (FEAT-038)
    def _load_offset(self) -> None:
        """Lee el offset durable. Archivo ausente = primera ejecución. Ilegible/ inválido → ValueError
        (el sondeo falla cerrado hasta que el propietario lo repare; no se reprocesa a ciegas)."""
        path = self._offset_path
        if path.exists():
            value = json.loads(path.read_text(encoding="utf-8"))
            if type(value) is not int or value < 0:
                raise ValueError("offset inválido")
            self._offset = value
        self._loaded = True

    def _commit(self, offset: int) -> None:
        """Avanza el offset (memoria primero: sin reproceso en este proceso) y lo persiste de forma atómica.
        Si persistir falla, se registra y se sigue: tras un reinicio se reentregan las actualizaciones no
        confirmadas (al menos una vez; ver idempotencia de bot.handle_update)."""
        self._offset = offset
        if self._offset_path is None:
            return
        tmp = self._offset_path.with_name(self._offset_path.name + ".tmp")
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
            try:
                os.write(fd, str(offset).encode())
                os.fsync(fd)
            finally:
                os.close(fd)
            os.replace(tmp, self._offset_path)
            dfd = os.open(self._offset_path.parent, os.O_RDONLY)          # el renombrado también es durable
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
            self._persist_alerted = False
        except OSError as exc:
            _log.warning("no se pudo persistir el offset de Telegram (%s)", type(exc).__name__)
            if self._alert is not None and not self._persist_alerted:       # un solo aviso por episodio
                self._persist_alerted = True
                try:
                    self._alert("No se pudo guardar el offset de Telegram; tras un reinicio se reentregarán "
                                "actualizaciones recientes.")
                except Exception:                                           # noqa: BLE001
                    pass

    def set_alert(self, fn) -> None:
        """Aviso al propietario (bot.notify_owner) ante un fallo al persistir el offset."""
        self._alert = fn

    def _drain(self, batch: list[dict]) -> Iterator[dict]:
        for update in batch:
            yield update                                   # el consumidor la procesa aquí…
            self._commit(update["update_id"] + 1)          # …y solo al volver por la siguiente se confirma

    def get_updates(self) -> Iterator[dict]:
        """Long polling de `getUpdates`. Cualquier fallo (red, tiempo, HTTP, JSON, `ok:false`, forma
        inesperada, offset ilegible) → sin actualizaciones y sin avanzar el offset. No concede autoridad:
        el bot valida remitente, estado y vigencia."""
        try:
            if not self._loaded:
                self._load_offset()
            body: dict = {"timeout": POLL_TIMEOUT, "allowed_updates": ALLOWED_UPDATES}
            if self._offset is not None:
                body["offset"] = self._offset
            result = self._call("getUpdates", body, timeout=POLL_TIMEOUT + self._timeout)
            if type(result) is not list or not all(
                    isinstance(u, dict) and type(u.get("update_id")) is int and u["update_id"] >= 0 for u in result):
                raise TransportError("getUpdates: actualizaciones malformadas")
        except Exception as exc:                                   # noqa: BLE001  Fail-Closed
            _log.warning("getUpdates sin resultado (%s)", type(exc).__name__)
            return iter(())
        floor = self._offset or 0
        batch = sorted((u for u in result if u["update_id"] >= floor), key=lambda u: u["update_id"])
        return self._drain(batch)


class TransportConfigError(RuntimeError):
    """Configuración del transporte insuficiente. El mensaje nunca contiene el token."""


def build_transport_from_file(path, *, offset_path=None) -> "HttpTelegramTransport":
    """Fábrica para la CLI Paper (FEAT-037): lee el token del archivo de secretos indicado (ruta opaca) con
    `CredentialVault` (ámbito `telegram_bot`). Un token presente en el entorno del proceso se rechaza. Sin red:
    solo construye el transporte. Cualquier fallo → TransportConfigError sin encadenar (nunca arrastra el token)."""
    from pathlib import Path
    from swingpilot.security.credentials import process_env_violations
    if process_env_violations():
        raise TransportConfigError("credenciales presentes en el entorno del proceso")
    try:
        return HttpTelegramTransport.from_vault(CredentialVault.from_env_file(Path(path)), offset_path=offset_path)
    except Exception as exc:                       # noqa: BLE001
        raise TransportConfigError(f"token de Telegram no disponible ({type(exc).__name__})") from None
