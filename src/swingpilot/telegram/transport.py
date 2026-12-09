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
import urllib.error
import urllib.request
from typing import Protocol

from swingpilot.security.credentials import CredentialVault, Secret

API_BASE = "https://api.telegram.org"


class TransportError(RuntimeError):
    """Fallo de envío. El mensaje nunca contiene el token."""


class TelegramTransport(Protocol):
    def send_message(self, chat_id: str, text: str, buttons: list[tuple[str, str]] | None = None) -> str:
        """Envía `text` con botones opcionales [(etiqueta, callback_data)]; devuelve el message_id."""

    def disable_buttons(self, chat_id: str, message_id: str) -> None:
        """Retira los botones de un mensaje (solicitud vencida o ya resuelta)."""

    def get_updates(self) -> list[dict]:
        """Actualizaciones nuevas de la Bot API (el transporte lleva su propio offset). Opcional: el
        runner solo hace sondeo si el transporte lo ofrece. `HttpTelegramTransport` aún no lo
        implementa (red real; fuera de alcance hasta IMPL-6)."""


class HttpTelegramTransport:
    """Cliente HTTP real de la Bot API. Sin dependencias nuevas. No se ejercita en pruebas."""

    __slots__ = ("_token", "_timeout")

    def __init__(self, token: Secret, *, timeout: float = 10.0):
        if type(token) is not Secret:
            raise TypeError("el token debe ser un Secret de CredentialVault")
        self._token, self._timeout = token, timeout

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

    def _call(self, method: str, body: dict) -> dict:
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
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:   # noqa: S310 (URL fija https)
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


class TransportConfigError(RuntimeError):
    """Configuración del transporte insuficiente. El mensaje nunca contiene el token."""


def build_transport_from_file(path) -> "HttpTelegramTransport":
    """Fábrica para la CLI Paper (FEAT-037): lee el token del archivo de secretos indicado (ruta opaca) con
    `CredentialVault` (ámbito `telegram_bot`). Un token presente en el entorno del proceso se rechaza. Sin red:
    solo construye el transporte. Cualquier fallo → TransportConfigError sin encadenar (nunca arrastra el token)."""
    from pathlib import Path
    from swingpilot.security.credentials import process_env_violations
    if process_env_violations():
        raise TransportConfigError("credenciales presentes en el entorno del proceso")
    try:
        return HttpTelegramTransport.from_vault(CredentialVault.from_env_file(Path(path)))
    except Exception as exc:                       # noqa: BLE001
        raise TransportConfigError(f"token de Telegram no disponible ({type(exc).__name__})") from None
