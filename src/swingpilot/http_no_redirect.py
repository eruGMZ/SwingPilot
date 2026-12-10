"""HTTP sin redirecciones (FEAT-043): los dos transportes reales de `urllib` rechazan toda 3xx.

Un opener privado por llamada (nunca `install_opener`): con `redirect_request` → None, `urllib` no
sigue el `Location` y lanza `HTTPError` con el código 3xx, como con cualquier otro estado no 2xx.
"""
import urllib.request


class _RejectRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def open_no_redirect(req: urllib.request.Request, *, timeout: float):
    """Como `urllib.request.urlopen(req, timeout=...)`, sin seguir redirecciones."""
    return urllib.request.build_opener(_RejectRedirects).open(req, timeout=timeout)
