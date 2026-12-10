"""Servidor HTTP local (127.0.0.1) para las pruebas de redirección de FEAT-043. Registra cada petición."""
import contextlib
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

REDIRECT_CODES = (301, 302, 303, 307, 308)


@pytest.fixture(autouse=True)
def no_proxy_env(monkeypatch):
    """Sin proxy del entorno: las peticiones a 127.0.0.1 deben ir directas al servidor local."""
    for name in ("http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.upper(), raising=False)


def redirect_to(code: int, location: str):
    return code, {"Location": location}, b""


@contextlib.contextmanager
def serve(response, *, delay: float = 0.0):
    """`response` = (estado, cabeceras, cuerpo). Cede un objeto con `.url` y `.requests` [(método, ruta)]."""
    status, headers, body = response

    class Handler(BaseHTTPRequestHandler):
        def _answer(self):
            server.requests.append((self.command, self.path))
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            time.sleep(delay)
            with contextlib.suppress(OSError):          # el cliente pudo haber abandonado (timeout)
                self.send_response(status)
                for name, value in {**headers, "Content-Length": str(len(body))}.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body)

        do_GET = do_POST = _answer

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.requests = []
    server.url = f"http://127.0.0.1:{server.server_address[1]}"
    thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
