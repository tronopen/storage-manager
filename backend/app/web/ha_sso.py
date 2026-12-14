"""Home Assistant OAuth2 + PKCE SSO for the /web admin UI.

Enabled only when ``HA_URL`` is defined. Identity is resolved from Home
Assistant's WebSocket ``auth/current_user`` response (id, name, is_owner).
"""

import base64
import hashlib
import hmac
import os
import secrets
from urllib.parse import urlencode

import aiohttp
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

DEFAULT_CLIENT_ID = "https://storage.josecpolo.com/"
DEFAULT_REDIRECT_URI = "https://storage.josecpolo.com/web/auth/ha/callback"
STATE_COOKIE = "sm_ha_oauth"
STATE_MAX_AGE = 10 * 60  # 10 minutes
_HA_SALT = "storage-manager-web-ha-oauth"


def is_enabled() -> bool:
    return bool(os.environ.get("HA_URL"))


def ha_url() -> str:
    """Public HA URL used for browser redirects (authorize)."""
    return (os.environ.get("HA_URL") or "").rstrip("/")


def internal_url() -> str:
    """Backend-to-HA base URL for token POST and WebSocket (defaults to HA_URL)."""
    return (os.environ.get("HA_INTERNAL_URL") or os.environ.get("HA_URL") or "").rstrip("/")


def client_id() -> str:
    return os.environ.get("HA_CLIENT_ID") or DEFAULT_CLIENT_ID


def redirect_uri() -> str:
    return os.environ.get("HA_REDIRECT_URI") or DEFAULT_REDIRECT_URI


def _state_serializer() -> URLSafeTimedSerializer:
    token = os.environ.get("API_TOKEN") or "storage-manager-web-no-token"
    secret = hashlib.sha256(
        f"storage-manager-web-session:{token}".encode("utf-8")
    ).hexdigest()
    return URLSafeTimedSerializer(secret, salt=_HA_SALT)


def make_pkce() -> tuple[str, str]:
    """Return (code_verifier, code_challenge) using S256."""
    code_verifier = secrets.token_urlsafe(48)  # 64 URL-safe characters
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    code_challenge = (
        base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    )
    return code_verifier, code_challenge


def start_authorization() -> tuple[str, str]:
    """Return (authorize_url, signed_state_cookie_value)."""
    state = secrets.token_urlsafe(32)
    code_verifier, code_challenge = make_pkce()
    cookie_value = _state_serializer().dumps(
        {"state": state, "verifier": code_verifier}
    )
    params = {
        "response_type": "code",
        "client_id": client_id(),
        "redirect_uri": redirect_uri(),
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    return f"{ha_url()}/auth/authorize?{urlencode(params)}", cookie_value


def validate_state(state: str | None, cookie: str | None) -> str | None:
    """Return the stored code_verifier when state matches, else None."""
    if not state or not cookie:
        return None
    try:
        payload = _state_serializer().loads(cookie, max_age=STATE_MAX_AGE)
    except (BadSignature, SignatureExpired):
        return None
    if not isinstance(payload, dict):
        return None
    expected = str(payload.get("state") or "")
    if not expected or not hmac.compare_digest(expected, state):
        return None
    verifier = payload.get("verifier")
    return verifier if isinstance(verifier, str) and verifier else None


def _ws_url() -> str:
    base = internal_url()
    if base.startswith("https://"):
        return "wss://" + base[len("https://") :] + "/api/websocket"
    if base.startswith("http://"):
        return "ws://" + base[len("http://") :] + "/api/websocket"
    return base + "/api/websocket"


async def exchange_code(code: str, code_verifier: str) -> str:
    """Exchange the authorization code for an access token."""
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "client_id": client_id(),
        "redirect_uri": redirect_uri(),
        "code_verifier": code_verifier,
    }
    timeout = aiohttp.ClientTimeout(total=15)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(
            f"{internal_url()}/auth/token",
            data=data,
        ) as response:
            if response.status != 200:
                raise RuntimeError(
                    f"HA token endpoint returned HTTP {response.status}"
                )
            payload = await response.json()
    access_token = payload.get("access_token") if isinstance(payload, dict) else None
    if not access_token:
        raise RuntimeError("HA token response has no access_token")
    return str(access_token)


async def fetch_current_user(access_token: str) -> dict:
    """Resolve the HA user behind an access token over WebSocket."""
    timeout = aiohttp.ClientTimeout(total=15)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.ws_connect(_ws_url()) as ws:
            first = await ws.receive_json()
            if not isinstance(first, dict) or first.get("type") != "auth_required":
                raise RuntimeError("Unexpected HA websocket greeting")
            await ws.send_json({"type": "auth", "access_token": access_token})
            auth_result = await ws.receive_json()
            if not isinstance(auth_result, dict) or auth_result.get("type") != "auth_ok":
                raise RuntimeError("HA websocket authentication failed")
            await ws.send_json(
                {"id": 1, "type": "auth/current_user"}
            )
            result = await ws.receive_json()
            if not isinstance(result, dict) or result.get("success") is not True:
                raise RuntimeError("HA current_user request failed")
            user = result.get("result")
            if not isinstance(user, dict) or user.get("id") is None:
                raise RuntimeError("HA current_user result is incomplete")
            return user