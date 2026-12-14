"""Unit tests for local web users, roles, setup, rate limit and HA SSO."""

from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import get_db
from app.main import app
from app.models.web_user import WebUser
from app.services import user_service
from app.web import auth as web_auth
from app.web import ha_sso
from app.web.auth import SESSION_COOKIE
from app.web.passwords import hash_password, verify_password


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    WebUser.__table__.create(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    session = Session()
    app.dependency_overrides[get_db] = lambda: session
    try:
        yield session
    finally:
        app.dependency_overrides.clear()
        session.close()
        engine.dispose()


def new_client():
    return TestClient(app)


def login(client, username, password):
    return client.post(
        "/web/login",
        data={"username": username, "password": password},
        follow_redirects=False,
    )


# --- passwords ---------------------------------------------------------------


def test_password_hash_format_and_verify():
    stored = hash_password("correct horse battery")
    parts = stored.split("$")
    assert parts[0] == "pbkdf2_sha256"
    assert parts[1] == "600000"
    assert verify_password("correct horse battery", stored) is True
    assert verify_password("wrong password", stored) is False
    assert verify_password("correct horse battery", None) is False
    assert verify_password("correct horse battery", "garbage") is False


# --- service rules -----------------------------------------------------------


def test_user_validation_and_last_admin_rules(db):
    admin = user_service.create_user(db, "Admin", "admin-pass-123", "admin")
    assert admin.username == "admin"
    with pytest.raises(ValueError):
        user_service.create_user(db, "admin", "another-pass-1", "viewer")
    with pytest.raises(ValueError):
        user_service.create_user(db, "x", "another-pass-1", "viewer")
    with pytest.raises(ValueError):
        user_service.create_user(db, "viewer1", "short", "viewer")
    with pytest.raises(ValueError):
        user_service.create_user(db, "viewer1", "long-enough-1", "owner")

    with pytest.raises(ValueError):
        user_service.set_active(db, admin, False)
    with pytest.raises(ValueError):
        user_service.delete_user(db, admin)
    with pytest.raises(ValueError):
        user_service.set_role(db, admin, "viewer")

    second = user_service.create_user(db, "admin2", "admin-pass-456", "admin")
    # With two active admins it is allowed to delete one of them.
    user_service.delete_user(db, admin)
    assert user_service.count_active_admins(db) == 1
    # The remaining admin is now the last one: every destructive action fails.
    with pytest.raises(ValueError):
        user_service.set_active(db, second, False)
    with pytest.raises(ValueError):
        user_service.delete_user(db, second)
    with pytest.raises(ValueError):
        user_service.set_role(db, second, "viewer")
    assert user_service.get_by_id(db, second.id) is not None


def test_authenticate_ok_and_ko(db):
    user_service.create_user(db, "polo", "polo-pass-123", "viewer")
    assert user_service.authenticate(db, "polo", "wrong-pass-1") is None
    assert user_service.authenticate(db, "nobody", "nobody-pass-123") is None
    user = user_service.authenticate(db, "polo", "polo-pass-123")
    assert user is not None
    assert user.last_login_at is not None
    user_service.set_active(db, user, False)
    assert user_service.authenticate(db, "polo", "polo-pass-123") is None


def test_upsert_sso_user_creates_and_links(db):
    owner = user_service.upsert_sso_user(db, "42", "Polo", True)
    assert owner.role == "admin"
    assert owner.password_hash is None
    assert owner.username == "polo"
    assert owner.ha_user_id == "42"

    again = user_service.upsert_sso_user(db, "42", "Polo Renombrado", False)
    assert again.id == owner.id
    assert again.display_name == "Polo Renombrado"
    assert again.role == "admin"

    # Different HA user whose name slug collides gets a unique username.
    guest = user_service.upsert_sso_user(db, "77", "Polo", False)
    assert guest.id != owner.id
    assert guest.role == "viewer"
    assert guest.username != owner.username
    assert user_service.get_by_ha_user_id(db, "77").id == guest.id


# --- web login / setup / roles ----------------------------------------------


def test_setup_first_admin_with_and_without_api_token(db, monkeypatch):
    client = new_client()
    r = client.get("/web", follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"] == "/web/setup"

    monkeypatch.setenv("API_TOKEN", "setup-token")
    r = client.post(
        "/web/setup",
        data={"username": "admin", "password": "admin-pass-123"},
        follow_redirects=False,
    )
    assert r.status_code == 401
    assert "Token incorrecto" in r.text

    r = client.post(
        "/web/setup",
        data={
            "username": "admin",
            "password": "admin-pass-123",
            "token": "setup-token",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert r.headers["location"] == "/web"
    assert user_service.count_active_admins(db) == 1
    assert client.get("/web").status_code == 200

    # Setup is closed once an active admin exists.
    r = client.get("/web/setup", follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"] == "/web/login"


def test_login_user_ok_and_ko(db):
    user_service.create_user(db, "polo", "polo-pass-123", "admin")
    client = new_client()
    r = login(client, "polo", "bad-password")
    assert r.status_code == 401
    assert "Usuario o contraseña incorrectos" in r.text

    r = login(client, "polo", "polo-pass-123")
    assert r.status_code == 303
    assert r.headers["location"] == "/web"
    assert SESSION_COOKIE in client.cookies
    assert client.get("/web").status_code == 200


def test_viewer_read_only_and_users_panel_admin_only(db):
    user_service.create_user(db, "admin", "admin-pass-123", "admin")
    user_service.create_user(db, "lector", "lector-pass-123", "viewer")

    viewer = new_client()
    assert login(viewer, "lector", "lector-pass-123").status_code == 303
    home = viewer.get("/web")
    assert home.status_code == 200
    assert "/web/users" not in home.text

    r = viewer.post("/web/categories", data={"name": "X"}, follow_redirects=False)
    assert r.status_code == 403
    assert "permisos de lectura" in r.text

    r = viewer.get("/web/users")
    assert r.status_code == 403
    assert "Solo los administradores" in r.text

    admin = new_client()
    assert login(admin, "admin", "admin-pass-123").status_code == 303
    page = admin.get("/web/users")
    assert page.status_code == 200
    assert "lector" in page.text
    assert "/web/users" in admin.get("/web").text


def test_users_panel_crud_actions(db):
    admin_user = user_service.create_user(db, "admin", "admin-pass-123", "admin")
    admin = new_client()
    assert login(admin, "admin", "admin-pass-123").status_code == 303

    r = admin.post(
        "/web/users",
        data={"username": "lector", "password": "lector-pass-123", "role": "viewer"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    viewer = user_service.get_by_username(db, "lector")
    assert viewer is not None and viewer.role == "viewer"

    r = admin.post(
        f"/web/users/{viewer.id}/role",
        data={"role": "admin"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert user_service.get_by_id(db, viewer.id).role == "admin"

    r = admin.post(
        f"/web/users/{viewer.id}/password",
        data={"password": "new-lector-pass"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert user_service.authenticate(db, "lector", "new-lector-pass") is not None

    r = admin.post(
        f"/web/users/{viewer.id}/active",
        data={"active": "false"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert user_service.get_by_id(db, viewer.id).active is False

    r = admin.post(f"/web/users/{viewer.id}/delete", follow_redirects=False)
    assert r.status_code == 303
    assert user_service.get_by_id(db, viewer.id) is None
    assert user_service.get_by_id(db, admin_user.id) is not None


def test_password_change_invalidates_previous_session(db):
    user_service.create_user(db, "admin", "admin-pass-123", "admin")
    viewer_user = user_service.create_user(db, "lector", "lector-pass-123", "viewer")

    admin = new_client()
    viewer = new_client()
    assert login(admin, "admin", "admin-pass-123").status_code == 303
    assert login(viewer, "lector", "lector-pass-123").status_code == 303
    assert viewer.get("/web").status_code == 200

    r = admin.post(
        f"/web/users/{viewer_user.id}/password",
        data={"password": "changed-viewer-pass"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    r = viewer.get("/web", follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"].startswith("/web/login")

    # Deleted users are also logged out.
    viewer2 = new_client()
    assert login(viewer2, "lector", "changed-viewer-pass").status_code == 303
    admin.post(f"/web/users/{viewer_user.id}/delete", follow_redirects=False)
    r = viewer2.get("/web", follow_redirects=False)
    assert r.status_code == 302


def test_login_rate_limit_429_and_reset_on_success(db):
    user_service.create_user(db, "polo", "polo-pass-123", "admin")
    client = new_client()
    for _ in range(5):
        assert login(client, "polo", "bad-password").status_code == 401
    r = login(client, "polo", "polo-pass-123")
    assert r.status_code == 429
    assert "Demasiados intentos" in r.text

    web_auth.reset_rate_limits()
    r = login(client, "polo", "polo-pass-123")
    assert r.status_code == 303


def test_login_token_emergency_still_works(db, monkeypatch):
    monkeypatch.setenv("API_TOKEN", "emergency-secret")
    user_service.create_user(db, "lector", "lector-pass-123", "viewer")
    client = new_client()
    bad = client.post(
        "/web/login", data={"token": "wrong", "next": "/web"}, follow_redirects=False
    )
    assert bad.status_code == 401
    assert "Token incorrecto" in bad.text
    good = client.post(
        "/web/login",
        data={"token": "emergency-secret", "next": "/web"},
        follow_redirects=False,
    )
    assert good.status_code == 303
    assert client.get("/web/users").status_code == 200


# --- Home Assistant SSO ------------------------------------------------------


class FakeHAOwner:
    def __init__(self, ha_id="1", name="Polo", is_owner=True):
        self.ha_id = ha_id
        self.name = name
        self.is_owner = is_owner
        self.token_post = None
        self.ws_sent = []


class FakeResponse:
    def __init__(self, status, payload):
        self.status = status
        self._payload = payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def json(self):
        return self._payload


class FakeWebSocket:
    def __init__(self, owner):
        self.owner = owner
        self.incoming = [{"type": "auth_required"}]

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def receive_json(self):
        return self.incoming.pop(0)

    async def send_json(self, payload):
        self.owner.ws_sent.append(payload)
        if payload.get("type") == "auth":
            self.incoming.append({"type": "auth_ok"})
        elif payload.get("type") == "auth/current_user":
            self.incoming.append(
                {
                    "id": 1,
                    "type": "result",
                    "success": True,
                    "result": {
                        "id": self.owner.ha_id,
                        "name": self.owner.name,
                        "is_owner": self.owner.is_owner,
                    },
                }
            )


class FakeClientSession:
    def __init__(self, owner):
        self.owner = owner

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def post(self, url, data=None):
        self.owner.token_post = {"url": url, "data": data}
        return FakeResponse(200, {"access_token": "ha-access-token"})

    def ws_connect(self, url):
        self.owner.ws_url = url
        return FakeWebSocket(self.owner)


def test_ha_sso_flow_creates_linked_admin(db, monkeypatch):
    monkeypatch.setenv("HA_URL", "https://hass.josecpolo.com")
    monkeypatch.setenv("HA_INTERNAL_URL", "http://192.168.50.113:8123")
    monkeypatch.setenv("HA_CLIENT_ID", "storage-client")
    monkeypatch.setenv(
        "HA_REDIRECT_URI", "https://storage.example/web/auth/ha/callback"
    )
    # With an https HA_URL and no internal URL the WS URL is wss://.
    monkeypatch.delenv("HA_INTERNAL_URL")
    assert ha_sso._ws_url() == "wss://hass.josecpolo.com/api/websocket"
    monkeypatch.setenv("HA_INTERNAL_URL", "http://192.168.50.113:8123")
    owner = FakeHAOwner()
    fake_aiohttp = SimpleNamespace(
        ClientSession=lambda **kwargs: FakeClientSession(owner),
        ClientTimeout=lambda **kwargs: None,
    )
    monkeypatch.setattr(ha_sso, "aiohttp", fake_aiohttp)

    client = new_client()
    r = client.get("/web/auth/ha", follow_redirects=False)
    assert r.status_code == 302
    location = urlparse(r.headers["location"])
    assert f"{location.scheme}://{location.netloc}{location.path}" == (
        "https://hass.josecpolo.com/auth/authorize"
    )
    params = parse_qs(location.query)
    assert params["response_type"] == ["code"]
    assert params["client_id"] == ["storage-client"]
    assert params["redirect_uri"] == ["https://storage.example/web/auth/ha/callback"]
    assert params["code_challenge_method"] == ["S256"]
    assert params["code_challenge"][0]
    assert "=" not in params["code_challenge"][0]
    state = params["state"][0]

    r = client.get(
        f"/web/auth/ha/callback?code=auth-code&state={state}",
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert r.headers["location"] == "/web"
    assert owner.token_post["url"] == "http://192.168.50.113:8123/auth/token"
    assert owner.token_post["data"]["grant_type"] == "authorization_code"
    assert owner.token_post["data"]["code"] == "auth-code"
    assert owner.token_post["data"]["code_verifier"]
    assert owner.ws_url == "ws://192.168.50.113:8123/api/websocket"
    assert owner.ws_sent[0] == {"type": "auth", "access_token": "ha-access-token"}

    user = user_service.get_by_ha_user_id(db, "1")
    assert user is not None
    assert user.role == "admin"
    assert user.display_name == "Polo"
    assert user.password_hash is None
    assert SESSION_COOKIE in client.cookies
    assert client.get("/web").status_code == 200

    # A non-owner HA user is linked as viewer.
    monkeypatch.setattr(ha_sso, "aiohttp", fake_aiohttp)
    guest_owner = FakeHAOwner(ha_id="2", name="Invitado", is_owner=False)
    monkeypatch.setattr(ha_sso, "aiohttp", SimpleNamespace(
        ClientSession=lambda **kwargs: FakeClientSession(guest_owner),
        ClientTimeout=lambda **kwargs: None,
    ))
    guest = new_client()
    r = guest.get("/web/auth/ha", follow_redirects=False)
    state2 = parse_qs(urlparse(r.headers["location"]).query)["state"][0]
    r = guest.get(
        f"/web/auth/ha/callback?code=code2&state={state2}",
        follow_redirects=False,
    )
    assert r.status_code == 303
    guest_user = user_service.get_by_ha_user_id(db, "2")
    assert guest_user.role == "viewer"


def test_ha_sso_state_mismatch_and_disabled(db, monkeypatch):
    client = new_client()
    r = client.get("/web/auth/ha", follow_redirects=False)
    assert r.status_code == 302
    assert "/web/login?err=" in r.headers["location"]

    monkeypatch.setenv("HA_URL", "http://ha.local:8123")
    r = client.get("/web/auth/ha", follow_redirects=False)
    state = parse_qs(urlparse(r.headers["location"]).query)["state"][0]
    bad = client.get(
        f"/web/auth/ha/callback?code=auth-code&state={state}-tampered",
        follow_redirects=False,
    )
    assert bad.status_code == 302
    assert "/web/login?err=" in bad.headers["location"]
    assert user_service.list_users(db) == []