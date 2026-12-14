"""Authentication and authorization for the /web admin UI.

Sessions are itsdangerous-signed cookies (HttpOnly, SameSite=Lax, 12h). A
session either belongs to a local/SSO user (uid/username/role plus a fragment
of the password hash so password resets and deletions invalidate it) or is an
emergency API-token session with full admin access. Authorization (viewer
read-only and admin-only /web/users) is enforced centrally here.
"""

import hashlib
import hmac
import os
import time
from dataclasses import dataclass

from fastapi import Depends, Request
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy.orm import Session

from app.database import get_db
from app.services import user_service

SESSION_COOKIE = "sm_web_session"
SESSION_MAX_AGE = 12 * 3600  # 12 hours
_SALT = "storage-manager-web-session"

RATE_LIMIT_WINDOW = 5 * 60
RATE_LIMIT_MAX_FAILURES = 5
_FAILURES: dict[str, list[float]] = {}


@dataclass
class WebSession:
    uid: int | None
    username: str
    role: str
    is_token: bool = False

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    @property
    def label(self) -> str:
        return "Token API" if self.is_token else self.username


class WebAuthRequired(Exception):
    """Raised when a protected /web route has no valid session."""

    def __init__(self, next_path: str = "/web"):
        self.next_path = next_path


class SetupRequired(Exception):
    """Raised when there are no active users and the first admin is needed."""

    def __init__(self, next_path: str = "/web"):
        self.next_path = next_path


class WebForbidden(Exception):
    """Raised when an authenticated session lacks permission for a request."""

    def __init__(self, message: str | None = None, code: str = "errors.forbidden"):
        # ``message`` is kept for callers that want a literal text; otherwise
        # the exception handler translates ``code`` into the request locale.
        self.message = message
        self.code = code


def auth_enabled() -> bool:
    return bool(os.environ.get("API_TOKEN"))


def _serializer() -> URLSafeTimedSerializer:
    token = os.environ.get("API_TOKEN") or "storage-manager-web-no-token"
    secret = hashlib.sha256(
        f"storage-manager-web-session:{token}".encode("utf-8")
    ).hexdigest()
    return URLSafeTimedSerializer(secret, salt=_SALT)


def _password_fragment(password_hash: str | None) -> str:
    return hashlib.sha256((password_hash or "").encode("utf-8")).hexdigest()[:16]


def make_session_cookie(user) -> str:
    payload = {
        "web": True,
        "uid": user.id,
        "u": user.username,
        "role": user.role,
        "ph": _password_fragment(user.password_hash),
    }
    return _serializer().dumps(payload)


def make_token_session_cookie() -> str:
    return _serializer().dumps({"web": True, "token": True, "role": "admin"})


def _load_payload(cookie: str | None) -> dict | None:
    if not cookie:
        return None
    try:
        payload = _serializer().loads(cookie, max_age=SESSION_MAX_AGE)
    except (BadSignature, SignatureExpired):
        return None
    if not isinstance(payload, dict) or payload.get("web") is not True:
        return None
    return payload


def resolve_session(cookie: str | None, db: Session | None) -> WebSession | None:
    payload = _load_payload(cookie)
    if payload is None:
        return None
    if payload.get("token") is True:
        if not auth_enabled():
            return None
        if payload.get("role") != "admin":
            return None
        return WebSession(uid=None, username="token", role="admin", is_token=True)
    uid = payload.get("uid")
    if uid is None or db is None:
        return None
    try:
        uid = int(uid)
    except (TypeError, ValueError):
        return None
    user = user_service.get_by_id(db, uid)
    if user is None or not user.active:
        return None
    if not hmac.compare_digest(
        str(payload.get("ph") or ""), _password_fragment(user.password_hash)
    ):
        return None
    if payload.get("u") != user.username:
        return None
    return WebSession(uid=user.id, username=user.username, role=user.role)


def is_valid_session(cookie: str | None, db: Session | None = None) -> bool:
    return resolve_session(cookie, db) is not None


def check_token(candidate: str | None) -> bool:
    expected = os.environ.get("API_TOKEN")
    if not expected:
        return True
    if candidate is None:
        return False
    return hmac.compare_digest(candidate, expected)


def _request_next_path(request: Request) -> str:
    next_path = request.url.path
    if request.url.query:
        next_path = f"{next_path}?{request.url.query}"
    return next_path


def require_web_auth(
    request: Request, db: Session = Depends(get_db)
) -> WebSession:
    """Central dependency for protected /web routes (auth + role policy)."""
    session = resolve_session(request.cookies.get(SESSION_COOKIE), db)
    if session is None:
        next_path = _request_next_path(request)
        if user_service.count_active_users(db) == 0:
            raise SetupRequired(next_path=next_path)
        raise WebAuthRequired(next_path=next_path)

    request.state.web_session = session
    if not session.is_admin:
        path = request.url.path
        if request.method not in ("GET", "HEAD"):
            raise WebForbidden(code="errors.read_only")
        if path == "/web/users" or path.startswith("/web/users/"):
            raise WebForbidden(code="errors.admin_only")
    return session


# ---------------------------------------------------------------------------
# In-memory login rate limiting (per client IP)
# ---------------------------------------------------------------------------


def _prune(ip: str, now: float) -> list[float]:
    entries = [
        ts for ts in _FAILURES.get(ip, []) if now - ts < RATE_LIMIT_WINDOW
    ]
    if entries:
        _FAILURES[ip] = entries
    else:
        _FAILURES.pop(ip, None)
    return entries


def is_rate_limited(ip: str) -> bool:
    now = time.time()
    return len(_prune(ip, now)) >= RATE_LIMIT_MAX_FAILURES


def record_login_failure(ip: str) -> None:
    now = time.time()
    entries = _prune(ip, now)
    entries.append(now)
    _FAILURES[ip] = entries


def clear_login_failures(ip: str) -> None:
    _FAILURES.pop(ip, None)


def reset_rate_limits() -> None:
    _FAILURES.clear()
