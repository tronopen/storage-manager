"""Autenticación de la web de administración (/web).

Cuando `API_TOKEN` está definido, /web exige un login con ese token y guarda
una cookie de sesión firmada con itsdangerous (HttpOnly, SameSite=Lax, 12h).
Sin `API_TOKEN` la web queda abierta, igual que la API.
"""

import hashlib
import os

from fastapi import Request
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

SESSION_COOKIE = "sm_web_session"
SESSION_MAX_AGE = 12 * 3600  # 12 horas
_SALT = "storage-manager-web-session"


class WebAuthRequired(Exception):
    """Se lanza cuando falta una sesión válida en una ruta protegida de /web."""

    def __init__(self, next_path: str = "/web"):
        self.next_path = next_path


def auth_enabled() -> bool:
    return bool(os.environ.get("API_TOKEN"))


def _serializer() -> URLSafeTimedSerializer | None:
    token = os.environ.get("API_TOKEN")
    if not token:
        return None
    secret = hashlib.sha256(
        f"storage-manager-web-session:{token}".encode("utf-8")
    ).hexdigest()
    return URLSafeTimedSerializer(secret, salt=_SALT)


def make_session_cookie() -> str:
    serializer = _serializer()
    assert serializer is not None
    return serializer.dumps({"web": True})


def is_valid_session(cookie: str | None) -> bool:
    if not auth_enabled():
        return True
    if not cookie:
        return False
    serializer = _serializer()
    if serializer is None:
        return False
    try:
        payload = serializer.loads(cookie, max_age=SESSION_MAX_AGE)
    except (BadSignature, SignatureExpired):
        return False
    return isinstance(payload, dict) and payload.get("web") is True


def check_token(candidate: str | None) -> bool:
    expected = os.environ.get("API_TOKEN")
    if not expected:
        return True
    return candidate is not None and candidate == expected


def require_web_auth(request: Request) -> None:
    """Dependencia para rutas protegidas de /web."""
    if not auth_enabled():
        return
    if is_valid_session(request.cookies.get(SESSION_COOKIE)):
        return
    next_path = request.url.path
    if request.url.query:
        next_path = f"{next_path}?{request.url.query}"
    raise WebAuthRequired(next_path=next_path)
