"""Flujo completo de la web /web contra PostgreSQL real (solo *_test)."""

import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import app.database
from app.main import app as fastapi_app

TABLES = "web_users, movements, box_inventory, item_alias, items, categories, boxes"

pytestmark = pytest.mark.skipif(
    not os.environ.get("POSTGRES_DB", "").endswith("_test"),
    reason="solo se ejecuta sobre una base de datos de test (POSTGRES_DB=*_test)",
)


@pytest.fixture(autouse=True)
def clean_db():
    with app.database.engine.begin() as conn:
        conn.execute(text(f"TRUNCATE TABLE {TABLES} RESTART IDENTITY CASCADE"))


@pytest.fixture
def client():
    return TestClient(fastapi_app)


def test_web_full_flow(client):
    # First-run setup creates the local admin and logs in.
    r = client.post(
        "/web/setup",
        data={"username": "admin", "password": "admin-pass-123"},
        follow_redirects=False,
    )
    assert r.status_code == 303

    # Crear categoría y caja desde la web
    r = client.post("/web/categories", data={"name": "Herramientas"}, follow_redirects=False)
    assert r.status_code == 303

    r = client.post(
        "/web/boxes/new",
        data={"description": "Material de red", "location": "Trastero", "nfc_tag": "NFC-9"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    box_id = int(r.headers["location"].split("/web/boxes/")[1].split("?")[0])

    # Formulario de alta de artículo disponible
    assert client.get("/web/items/new").status_code == 200

    r = client.post(
        "/web/items/new",
        data={
            "name": "Pendrive USB",
            "description": "8 GB",
            "category_id": "1",
            "unit": "ud",
            "aliases": "",
        },
    )
    assert r.status_code == 200
    assert "Pendrive USB" in r.text
    item_id = client.get("/api/items?q=pendrive").json()[0]["id"]

    # Quick add de artículo existente por nombre
    r = client.post(
        f"/web/boxes/{box_id}/add",
        data={"item_name": "Pendrive USB", "quantity": "3"},
        follow_redirects=False,
    )
    assert r.status_code == 303

    detail = client.get(f"/web/boxes/{box_id}")
    assert detail.status_code == 200
    assert "Pendrive USB" in detail.text
    assert 'value="3"' in detail.text
    assert "3 unidades en total" in detail.text

    # Buscador: caja y cantidad
    search = client.get("/web?q=pendrive")
    assert search.status_code == 200
    assert "CAJ-001" in search.text
    assert "3 ud" in search.text

    # Listado y detalle de artículos
    assert "Pendrive USB" in client.get("/web/items").text
    item_page = client.get(f"/web/items/{item_id}")
    assert item_page.status_code == 200
    assert "CAJ-001" in item_page.text

    # Alias
    r = client.post(
        f"/web/items/{item_id}/aliases",
        data={"alias": "pincho"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert "pincho" in client.get(f"/web/items/{item_id}").text

    # Editar caja
    r = client.post(
        f"/web/boxes/{box_id}/edit",
        data={
            "description": "Red",
            "location": "Garaje",
            "nfc_tag": "NFC-9",
            "capacity_note": "",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert "Garaje" in client.get(f"/web/boxes/{box_id}").text

    # Quitar cantidad con el botón − (HTMX, devuelve el fragmento)
    r = client.post(
        f"/web/boxes/{box_id}/items/{item_id}/delta",
        data={"delta": "-1"},
        headers={"HX-Request": "true"},
    )
    assert r.status_code == 200
    assert 'value="2"' in r.text
    assert "2 unidades en total" in r.text

    # Movimientos con filtro
    movements = client.get(f"/web/movements?box_id={box_id}")
    assert movements.status_code == 200
    assert "REMOVE" in movements.text
    assert "ADD" in movements.text

    # Crear artículo similar: aviso y fusión en el existente
    similar = client.post(
        "/web/items/new",
        data={
            "name": "Pendrive USBB",
            "description": "",
            "category_id": "1",
            "unit": "ud",
            "aliases": "",
        },
    )
    assert similar.status_code == 200
    assert "Hay artículos parecidos" in similar.text
    assert "Usar el existente" in similar.text
    dup_id = client.get("/api/items?q=Pendrive%20USBB").json()[0]["id"]

    r = client.post(
        f"/web/items/{dup_id}/merge",
        data={"into_item_id": str(item_id)},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert r.headers["location"].startswith(f"/web/items/{item_id}")

    # Baja lógica de caja
    r = client.post(f"/web/boxes/{box_id}/delete", follow_redirects=False)
    assert r.status_code == 303
    assert client.get(f"/api/boxes/{box_id}").json()["active"] is False


def test_web_users_flow(client):
    """setup -> login -> create viewer -> viewer read-only -> password reset."""
    t = TestClient(fastapi_app)

    # First-run setup creates the admin and logs in.
    r = t.post(
        "/web/setup",
        data={"username": "admin", "password": "admin-pass-123"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert r.headers["location"] == "/web"

    # Logout and login with the local user.
    r = t.post("/web/logout", follow_redirects=False)
    assert r.status_code == 303
    r = t.post(
        "/web/login",
        data={"username": "admin", "password": "wrong-password"},
        follow_redirects=False,
    )
    assert r.status_code == 401
    r = t.post(
        "/web/login",
        data={"username": "admin", "password": "admin-pass-123"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert r.headers["location"] == "/web"

    # Admin creates a viewer from the users panel.
    r = t.post(
        "/web/users",
        data={"username": "lector", "password": "lector-pass-123", "role": "viewer"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    page = t.get("/web/users")
    assert page.status_code == 200
    assert "lector" in page.text

    # A second client logs in as viewer: GET allowed, POST and /web/users 403.
    viewer = TestClient(fastapi_app)
    r = viewer.post(
        "/web/login",
        data={"username": "lector", "password": "lector-pass-123"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert viewer.get("/web").status_code == 200
    r = viewer.post("/web/categories", data={"name": "No permitido"}, follow_redirects=False)
    assert r.status_code == 403
    assert viewer.get("/web/users").status_code == 403

    # Admin resets the viewer password: the old viewer session is invalidated.
    with app.database.engine.connect() as conn:
        viewer_id = conn.execute(
            text("SELECT id FROM web_users WHERE username_norm = 'lector'")
        ).scalar_one()
    r = t.post(
        f"/web/users/{viewer_id}/password",
        data={"password": "lector-pass-456"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    r = viewer.get("/web", follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"].startswith("/web/login")
    r = viewer.post(
        "/web/login",
        data={"username": "lector", "password": "lector-pass-456"},
        follow_redirects=False,
    )
    assert r.status_code == 303


def test_setup_and_sso_mark_last_login(client):
    r = client.post(
        "/web/setup",
        data={"username": "admin", "password": "admin-pass-123"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    with app.database.engine.connect() as conn:
        assert (
            conn.execute(
                text("SELECT last_login_at FROM web_users WHERE username = 'admin'")
            ).scalar()
            is not None
        )

    from app.database import SessionLocal
    from app.services import user_service

    db = SessionLocal()
    try:
        user = user_service.upsert_sso_user(db, "ha-1", "Polo", True)
        assert user.last_login_at is not None
        assert user.role == "admin"
    finally:
        db.close()
