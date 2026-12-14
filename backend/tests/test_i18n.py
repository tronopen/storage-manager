"""Tests for the /web i18n layer (catalogs, locale resolution, selector, dates)."""

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.database import get_db
from app.main import app
from app.web import i18n
from app.web.auth import SESSION_COOKIE

TEMPLATES_DIR = Path(__file__).resolve().parents[1] / "app" / "web" / "templates"


class FakeDB:
    def commit(self):
        pass

    def rollback(self):
        pass


@pytest.fixture
def client(monkeypatch):
    from app.services import user_service
    from app.web import auth as web_auth

    monkeypatch.setattr(user_service, "count_active_users", lambda db: 1)
    app.dependency_overrides[get_db] = lambda: FakeDB()
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def test_catalogs_have_identical_keys_and_no_empty_values():
    es = i18n.CATALOGS["es"]
    en = i18n.CATALOGS["en"]
    assert set(es) == set(en)
    assert all(isinstance(v, str) and v.strip() for v in es.values())
    assert all(isinstance(v, str) and v.strip() for v in en.values())
    assert i18n.DEFAULT == "es"
    assert i18n.SUPPORTED == ("es", "en")


def test_login_defaults_to_spanish(client):
    response = client.get("/web/login")
    assert response.status_code == 200
    assert "Entrar · Storage Manager" in response.text
    assert "Usuario" in response.text
    assert "/web/lang/en" in response.text


def test_login_accept_language_english(client):
    response = client.get("/web/login", headers={"Accept-Language": "en-US,en;q=0.9"})
    assert response.status_code == 200
    assert "Log in · Storage Manager" in response.text
    assert "Username" in response.text
    assert "/web/lang/es" in response.text


def test_cookie_beats_accept_language(client):
    client.cookies.set(i18n.LANG_COOKIE, "en")
    response = client.get("/web/login", headers={"Accept-Language": "es-ES,es;q=0.9"})
    assert response.status_code == 200
    assert "Log in · Storage Manager" in response.text


def test_query_lang_switches_language(client):
    response = client.get("/web/login?lang=en")
    assert response.status_code == 200
    assert "Log in · Storage Manager" in response.text


def test_lang_selector_sets_cookie_and_redirects(client):
    response = client.get("/web/lang/en?next=/web/boxes", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/web/boxes"
    cookie = response.headers["set-cookie"].lower()
    assert "sm_lang=en" in cookie
    assert "httponly" in cookie
    assert "samesite=lax" in cookie
    assert "max-age=31536000" in cookie
    assert "path=/" in cookie


def test_lang_selector_rejects_unknown_language(client):
    response = client.get("/web/lang/xx", follow_redirects=False)
    assert response.status_code == 404


def test_lang_selector_ignores_unsafe_next(client):
    response = client.get(
        "/web/lang/en?next=https://evil.example/phish", follow_redirects=False
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/web"


def test_lang_selector_available_on_setup(client, monkeypatch):
    from app.services import user_service

    monkeypatch.setattr(user_service, "count_active_users", lambda db: 0)
    response = client.get("/web/setup")
    assert response.status_code == 200
    assert "/web/lang/en" in response.text
    assert "Primer acceso" in response.text

    english = client.get("/web/lang/en?next=/web/setup", follow_redirects=False)
    assert english.status_code == 303
    client.cookies.set(i18n.LANG_COOKIE, "en")
    response = client.get("/web/setup")
    assert "First access" in response.text


def test_fmt_dt_spanish_and_english():
    ts = "2026-12-14T12:45:00+00:00"
    assert i18n.fmt_dt(ts, "es") == "14/12/2026 13:45"
    assert i18n.fmt_dt(ts, "en") == "12/14/2026 1:45 PM"
    assert i18n.fmt_dt(None) == ""


def test_all_template_keys_exist_in_catalogs():
    pattern = re.compile(r"\bt\(\s*['\"]([^'\"]+)['\"]")
    used = set()
    for path in sorted(TEMPLATES_DIR.glob("*.html")):
        used.update(pattern.findall(path.read_text(encoding="utf-8")))
    assert used, "no t() keys found in templates"
    for locale in i18n.SUPPORTED:
        missing = used - set(i18n.CATALOGS[locale])
        assert not missing, f"missing {locale} keys: {sorted(missing)}"


def test_t_fallback_and_missing_params():
    # Missing key falls back to the key itself.
    assert i18n.t("en", "does.not.exist") == "does.not.exist"
    # Missing format parameter leaves the placeholder instead of raising.
    assert "{code}" in i18n.t("es", "boxes.created")
    # Unknown locale falls back to Spanish.
    assert i18n.t("fr", "nav.search") == "Buscar"
