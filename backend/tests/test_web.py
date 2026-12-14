"""Tests de la web de administración (/web): login, búsqueda, cajas, artículos."""

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from app.database import get_db
from app.main import app
from app.services import (
    box_contents_service,
    box_service,
    category_service,
    item_service,
    movement_service,
)
from app.web.auth import SESSION_COOKIE


class FakeDB:
    def commit(self):
        pass

    def rollback(self):
        pass


@pytest.fixture
def client(monkeypatch):
    from app.services import user_service
    from app.web import auth as web_auth

    monkeypatch.setenv("API_TOKEN", "web-test-token")
    monkeypatch.setattr(user_service, "count_active_users", lambda db: 1)
    app.dependency_overrides[get_db] = lambda: FakeDB()
    with TestClient(app) as test_client:
        test_client.cookies.set(
            SESSION_COOKIE, web_auth.make_token_session_cookie()
        )
        yield test_client
    app.dependency_overrides.clear()


def make_box(**overrides):
    data = {
        "id": 1,
        "code": "CAJ-001",
        "token": UUID("00000000-0000-0000-0000-000000000001"),
        "description": "Material de red",
        "location": "Trastero",
        "nfc_tag": "NFC-001",
        "capacity_note": None,
        "active": True,
        "created_at": datetime(2026, 1, 1, tzinfo=timezone.utc),
        "updated_at": datetime(2026, 1, 1, tzinfo=timezone.utc),
    }
    data.update(overrides)
    return SimpleNamespace(**data)


def make_item(**overrides):
    data = {
        "id": 3,
        "name": "Pendrive USB",
        "normalized": "pendrive usb",
        "description": None,
        "unit": "ud",
        "active": True,
        "category_id": 1,
        "total_quantity": 2,
        "aliases": [],
    }
    data.update(overrides)
    return SimpleNamespace(**data)


def fake_detail(**overrides):
    detail = {
        "id": 3,
        "name": "Pendrive USB",
        "normalized": "pendrive usb",
        "description": None,
        "unit": "ud",
        "active": True,
        "attributes": {},
        "category_id": 1,
        "total_quantity": 2,
        "boxes": [
            {
                "box_id": 1,
                "code": "CAJ-001",
                "description": "Material de red",
                "quantity": 2,
            }
        ],
        "aliases": [],
    }
    detail.update(overrides)
    return detail


# --- login / logout ---------------------------------------------------------


def test_web_requires_login_when_api_token_set(client, monkeypatch):
    monkeypatch.setenv("API_TOKEN", "secret123")
    client.cookies.clear()
    response = client.get("/web", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"].startswith("/web/login")


def test_web_login_and_logout_cookie(client, monkeypatch):
    monkeypatch.setenv("API_TOKEN", "web-test-token")
    client.cookies.clear()

    bad = client.post("/web/login", data={"token": "wrong", "next": "/web"})
    assert bad.status_code == 401
    assert "Token incorrecto" in bad.text

    good = client.post(
        "/web/login",
        data={"token": "web-test-token", "next": "/web"},
        follow_redirects=False,
    )
    assert good.status_code == 303
    assert good.headers["location"] == "/web"
    set_cookie = good.headers["set-cookie"].lower()
    assert "httponly" in set_cookie
    assert "samesite=lax" in set_cookie
    assert "max-age=43200" in set_cookie
    assert SESSION_COOKIE in client.cookies

    home = client.get("/web")
    assert home.status_code == 200
    assert "¿Dónde está cada cosa?" in home.text

    logout = client.post("/web/logout", follow_redirects=False)
    assert logout.status_code == 303
    assert logout.headers["location"] == "/web/login"
    after = client.get("/web", follow_redirects=False)
    assert after.status_code == 302


def test_web_open_without_api_token(client, monkeypatch):
    from app.services import user_service

    monkeypatch.delenv("API_TOKEN", raising=False)
    client.cookies.clear()
    monkeypatch.setattr(user_service, "count_active_users", lambda db: 0)
    response = client.get("/web", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == "/web/setup"


# --- buscar -----------------------------------------------------------------


def test_search_shows_box_and_quantity(client, monkeypatch):
    item = make_item(total_quantity=3)
    monkeypatch.setattr(
        item_service, "get_items", lambda db, q=None, **kwargs: ([item], 1)
    )
    monkeypatch.setattr(
        item_service,
        "get_item_detail",
        lambda db, item_id: fake_detail(total_quantity=3),
    )

    response = client.get("/web?q=pendrive")

    assert response.status_code == 200
    assert "Pendrive USB" in response.text
    assert "CAJ-001" in response.text
    assert "Material de red" in response.text
    assert "2 ud" in response.text
    assert "/web/boxes/1" in response.text


# --- cajas ------------------------------------------------------------------


def test_create_box_by_form(client, monkeypatch):
    captured = {}

    def fake_create_box(db, data):
        captured["data"] = data
        return make_box(id=5, code="CAJ-005", description=data.description)

    monkeypatch.setattr(box_service, "create_box", fake_create_box)

    response = client.post(
        "/web/boxes/new",
        data={
            "description": "Herramientas",
            "location": "Garaje",
            "nfc_tag": "",
            "capacity_note": "",
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"].startswith("/web/boxes/5")
    assert captured["data"].description == "Herramientas"
    assert captured["data"].location == "Garaje"
    assert captured["data"].nfc_tag is None


def test_quick_add_existing_item_by_form(client, monkeypatch):
    box = make_box(id=1, code="CAJ-001")
    item = make_item(id=3, name="Pendrive USB", normalized="pendrive usb")
    captured = {}

    monkeypatch.setattr(box_service, "get_box", lambda db, box_id: box)
    monkeypatch.setattr(
        item_service, "get_items", lambda db, q=None, **kwargs: ([item], 1)
    )

    def fake_create_movement(db, data):
        captured["movement"] = data
        return SimpleNamespace(id=1)

    monkeypatch.setattr(movement_service, "create_movement", fake_create_movement)

    response = client.post(
        "/web/boxes/1/add",
        data={"item_name": "Pendrive USB", "quantity": "2"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"].startswith("/web/boxes/1")
    mv = captured["movement"]
    assert mv.item_id == 3
    assert mv.movement_type == "ADD"
    assert mv.quantity == 2
    assert mv.destination_box_id == 1
    assert mv.source == "WEB"


# --- artículos --------------------------------------------------------------


def test_create_item_shows_similar_warning_with_button(client, monkeypatch):
    monkeypatch.setattr(
        item_service,
        "create_item",
        lambda db, data: SimpleNamespace(id=10, name=data.name),
    )
    monkeypatch.setattr(
        item_service,
        "get_item_detail",
        lambda db, item_id: fake_detail(
            id=10, name="Pendrive USBB", boxes=[], total_quantity=0
        ),
    )
    monkeypatch.setattr(
        item_service,
        "find_similar",
        lambda db, name, exclude_id=None: [
            {"id": 3, "name": "Pendrive USB", "similarity": 0.82}
        ],
    )
    monkeypatch.setattr(
        item_service,
        "get_items",
        lambda db, q=None, **kwargs: ([make_item(id=3, name="Pendrive USB")], 1),
    )
    monkeypatch.setattr(
        category_service,
        "get_categories",
        lambda db: [SimpleNamespace(id=1, name="Herramientas")],
    )

    response = client.post(
        "/web/items/new",
        data={
            "name": "Pendrive USBB",
            "description": "",
            "category_id": "1",
            "unit": "ud",
            "aliases": "",
        },
    )

    assert response.status_code == 200
    assert "Hay artículos parecidos" in response.text
    assert "Pendrive USB" in response.text
    assert "Usar el existente" in response.text
    assert 'name="into_item_id" value="3"' in response.text


# --- contenido de caja con +/− y edición manual -----------------------------


def _box_context(monkeypatch, quantity=2):
    box = make_box(id=1, code="CAJ-001")
    item = make_item(id=3, name="Pendrive USB", normalized="pendrive usb")
    monkeypatch.setattr(box_service, "get_box", lambda db, box_id: box)
    monkeypatch.setattr(
        box_contents_service,
        "get_box_contents",
        lambda db, b: {
            "box": box,
            "items": [
                {
                    "item_id": 3,
                    "name": "Pendrive USB",
                    "unit": "ud",
                    "quantity": quantity,
                }
            ],
            "total_units": quantity,
        },
    )
    monkeypatch.setattr(
        item_service, "get_items", lambda db, q=None, **kwargs: ([item], 1)
    )
    monkeypatch.setattr(box_service, "get_boxes", lambda db: [box])
    monkeypatch.setattr(category_service, "get_categories", lambda db: [])
    return box


def test_box_detail_shows_plus_minus_and_editable_input(client, monkeypatch):
    _box_context(monkeypatch, quantity=2)

    response = client.get("/web/boxes/1")

    assert response.status_code == 200
    html = response.text
    assert "qty-btn minus" in html
    assert "qty-btn plus" in html
    assert "qty-input" in html
    assert f"/web/boxes/1/items/3/delta" in html
    assert f"/web/boxes/1/items/3/set" in html
    assert 'hx-vals=\'{"delta": -1}\'' in html
    assert 'hx-vals=\'{"delta": 1}\'' in html
    assert 'value="2"' in html
    # El formulario antiguo de "Quitar" ya no está
    assert "/web/boxes/1/remove" not in html


def test_delta_plus_adds_one_unit(client, monkeypatch):
    _box_context(monkeypatch, quantity=2)
    captured = {}

    def fake_create_movement(db, data):
        captured["movement"] = data
        return SimpleNamespace(id=1)

    monkeypatch.setattr(movement_service, "create_movement", fake_create_movement)

    response = client.post(
        "/web/boxes/1/items/3/delta",
        data={"delta": "1"},
        headers={"HX-Request": "true"},
    )

    assert response.status_code == 200
    mv = captured["movement"]
    assert mv.movement_type == "ADD"
    assert mv.quantity == 1
    assert mv.destination_box_id == 1
    assert mv.source_box_id is None
    assert mv.source == "WEB"
    # Devuelve el fragmento, no la página completa
    assert 'id="box-contents"' in response.text
    assert "<html" not in response.text


def test_delta_minus_removes_one_unit(client, monkeypatch):
    _box_context(monkeypatch, quantity=2)
    captured = {}

    def fake_create_movement(db, data):
        captured["movement"] = data
        return SimpleNamespace(id=1)

    monkeypatch.setattr(movement_service, "create_movement", fake_create_movement)

    response = client.post(
        "/web/boxes/1/items/3/delta",
        data={"delta": "-1"},
        headers={"HX-Request": "true"},
    )

    assert response.status_code == 200
    mv = captured["movement"]
    assert mv.movement_type == "REMOVE"
    assert mv.quantity == 1
    assert mv.source_box_id == 1
    assert mv.destination_box_id is None


def test_set_quantity_uses_adjust(client, monkeypatch):
    _box_context(monkeypatch, quantity=2)
    captured = {}

    def fake_create_movement(db, data):
        captured["movement"] = data
        return SimpleNamespace(id=1)

    monkeypatch.setattr(movement_service, "create_movement", fake_create_movement)

    response = client.post(
        "/web/boxes/1/items/3/set",
        data={"quantity": "7"},
        headers={"HX-Request": "true"},
    )

    assert response.status_code == 200
    mv = captured["movement"]
    assert mv.movement_type == "ADJUST"
    assert mv.quantity == 7
    assert mv.destination_box_id == 1
    assert mv.source == "WEB"


def test_delta_error_returns_fragment_with_message(client, monkeypatch):
    _box_context(monkeypatch, quantity=1)

    def boom(db, data):
        raise ValueError("Insufficient stock in source box.")

    monkeypatch.setattr(movement_service, "create_movement", boom)

    response = client.post(
        "/web/boxes/1/items/3/delta",
        data={"delta": "-1"},
        headers={"HX-Request": "true"},
    )

    assert response.status_code == 400
    assert 'id="box-contents"' in response.text
    assert "Insufficient stock" in response.text


def test_delta_without_htmx_redirects(client, monkeypatch):
    _box_context(monkeypatch, quantity=2)
    monkeypatch.setattr(
        movement_service,
        "create_movement",
        lambda db, data: SimpleNamespace(id=1),
    )

    response = client.post(
        "/web/boxes/1/items/3/delta",
        data={"delta": "1"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/web/boxes/1"


def test_css_external_and_no_inline_styles(client, monkeypatch):
    _box_context(monkeypatch, quantity=2)

    page = client.get("/web/boxes/1")
    assert page.status_code == 200
    html = page.text
    assert '<link rel="stylesheet" href="/web/static/app.css">' in html
    assert "<style" not in html
    assert ' style="' not in html

    css = client.get("/web/static/app.css")
    assert css.status_code == 200
    assert "text/css" in css.headers["content-type"]
    assert ".qty-ctl" in css.text
    assert ".row-split" in css.text
