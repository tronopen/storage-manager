"""Tests de integración contra PostgreSQL real.

Requieren una base de datos vacía apuntada por las variables POSTGRES_*.
El esquema se crea con `alembic upgrade head` y cada test empieza con las
tablas truncadas, de forma que los invariantes de stock se comprueban contra
SQL de verdad y no contra mocks.
"""

import os

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text

import app.database
from app.main import app as fastapi_app

TABLES = "movements, box_inventory, item_alias, items, categories, boxes"

pytestmark = pytest.mark.skipif(
    not os.environ.get("POSTGRES_DB", "").endswith("_test"),
    reason="solo se ejecuta sobre una base de datos de test (POSTGRES_DB=*_test)",
)


@pytest.fixture(scope="session", autouse=True)
def migrate():
    cfg = Config("alembic.ini")
    cfg.set_main_option("script_location", "migrations")
    cfg.set_main_option("sqlalchemy.url", str(app.database.engine.url))
    command.upgrade(cfg, "head")


@pytest.fixture(autouse=True)
def clean_db():
    with app.database.engine.begin() as conn:
        conn.execute(text(f"TRUNCATE TABLE {TABLES} RESTART IDENTITY CASCADE"))


@pytest.fixture
def client():
    return TestClient(fastapi_app)


@pytest.fixture
def helpers(client):
    def make_category(name="Herramientas"):
        response = client.post("/api/categories", json={"name": name})
        assert response.status_code == 201, response.text
        return response.json()["id"]

    def make_item(category_id, name="Pendrive USB", unit="ud"):
        response = client.post(
            "/api/items",
            json={"name": name, "category_id": category_id, "unit": unit},
        )
        assert response.status_code == 201, response.text
        return response.json()["id"]

    def make_box(description="Prueba", location="Armario"):
        response = client.post(
            "/api/boxes",
            json={"description": description, "location": location},
        )
        assert response.status_code == 201, response.text
        return response.json()

    def stock(box_id, item_id):
        with app.database.engine.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT quantity FROM box_inventory "
                    "WHERE box_id = :b AND item_id = :i"
                ),
                {"b": box_id, "i": item_id},
            ).first()
        return row[0] if row else 0

    return make_category, make_item, make_box, stock


def test_categories_duplicate_is_409(client):
    assert client.post("/api/categories", json={"name": "Herramientas"}).status_code == 201
    dup = client.post("/api/categories", json={"name": "HERRAMIENTAS"})
    assert dup.status_code == 409


def test_item_normalization_is_unique(client, helpers):
    make_category, _, _, _ = helpers
    cat = make_category()
    first = client.post(
        "/api/items", json={"name": "Cámara Digital", "category_id": cat}
    )
    assert first.status_code == 201
    assert first.json()["normalized"] == "camara digital"

    dup = client.post(
        "/api/items", json={"name": "CAMARA  digital", "category_id": cat}
    )
    assert dup.status_code == 409
    assert str(first.json()["id"]) in str(dup.json()["detail"])


def test_add_then_remove_keeps_stock_consistent(client, helpers):
    make_category, make_item, make_box, stock = helpers
    cat = make_category()
    item = make_item(cat)
    box = make_box()

    add = client.post(
        "/api/movements",
        json={
            "item_id": item,
            "movement_type": "ADD",
            "quantity": 3,
            "destination_box_id": box["id"],
            "source": "WEB",
        },
    )
    assert add.status_code == 201, add.text
    assert stock(box["id"], item) == 3

    # Sacar más de lo que hay: 409 y el stock no se toca
    too_many = client.post(
        "/api/movements",
        json={
            "item_id": item,
            "movement_type": "REMOVE",
            "quantity": 5,
            "source_box_id": box["id"],
            "source": "WEB",
        },
    )
    assert too_many.status_code == 409
    assert too_many.json()["detail"]["available_quantity"] == 3
    assert stock(box["id"], item) == 3

    # Sacar exactamente lo que queda: la fila de inventario desaparece
    exact = client.post(
        "/api/movements",
        json={
            "item_id": item,
            "movement_type": "REMOVE",
            "quantity": 3,
            "source_box_id": box["id"],
            "source": "WEB",
        },
    )
    assert exact.status_code == 201, exact.text
    assert stock(box["id"], item) == 0


def test_transfer_moves_units_between_boxes(client, helpers):
    make_category, make_item, make_box, stock = helpers
    cat = make_category()
    item = make_item(cat)
    box_a = make_box("Caja A")
    box_b = make_box("Caja B")

    client.post(
        "/api/movements",
        json={
            "item_id": item,
            "movement_type": "ADD",
            "quantity": 5,
            "destination_box_id": box_a["id"],
            "source": "WEB",
        },
    )

    transfer = client.post(
        "/api/movements",
        json={
            "item_id": item,
            "movement_type": "TRANSFER",
            "quantity": 2,
            "source_box_id": box_a["id"],
            "destination_box_id": box_b["id"],
            "source": "NFC",
        },
    )
    assert transfer.status_code == 201, transfer.text
    assert stock(box_a["id"], item) == 3
    assert stock(box_b["id"], item) == 2

    with app.database.engine.connect() as conn:
        total = conn.execute(text("SELECT count(*) FROM movements")).scalar()
    assert total == 2


def test_transfer_to_same_box_is_rejected(client, helpers):
    make_category, make_item, make_box, stock = helpers
    cat = make_category()
    item = make_item(cat)
    box = make_box()

    client.post(
        "/api/movements",
        json={
            "item_id": item,
            "movement_type": "ADD",
            "quantity": 1,
            "destination_box_id": box["id"],
            "source": "WEB",
        },
    )
    same = client.post(
        "/api/movements",
        json={
            "item_id": item,
            "movement_type": "TRANSFER",
            "quantity": 1,
            "source_box_id": box["id"],
            "destination_box_id": box["id"],
            "source": "WEB",
        },
    )
    assert same.status_code == 422
    assert stock(box["id"], item) == 1


def test_add_to_unknown_box_is_404_and_writes_nothing(client, helpers):
    make_category, make_item, _, _ = helpers
    cat = make_category()
    item = make_item(cat)

    response = client.post(
        "/api/movements",
        json={
            "item_id": item,
            "movement_type": "ADD",
            "quantity": 1,
            "destination_box_id": 999,
            "source": "WEB",
        },
    )
    assert response.status_code == 404

    with app.database.engine.connect() as conn:
        rows = conn.execute(text("SELECT count(*) FROM box_inventory")).scalar()
        movements = conn.execute(text("SELECT count(*) FROM movements")).scalar()
    assert rows == 0
    assert movements == 0


def test_adjust_sets_absolute_quantity(client, helpers):
    make_category, make_item, make_box, stock = helpers
    cat = make_category()
    item = make_item(cat)
    box = make_box()

    added = client.post(
        "/api/movements",
        json={
            "item_id": item,
            "movement_type": "ADD",
            "quantity": 5,
            "destination_box_id": box["id"],
            "source": "API",
        },
    )
    assert added.status_code == 201, added.text
    assert stock(box["id"], item) == 5

    # Recuento: la caja queda en 2, no en 7
    adjusted = client.post(
        "/api/movements",
        json={
            "item_id": item,
            "movement_type": "ADJUST",
            "quantity": 2,
            "destination_box_id": box["id"],
            "source": "API",
            "notes": "recuento",
        },
    )
    assert adjusted.status_code == 201, adjusted.text
    assert stock(box["id"], item) == 2
    assert adjusted.json()["quantity"] == 2
    assert adjusted.json()["affected_boxes"][0]["quantity"] == 2

    # Recuento a cero: desaparece la fila de inventario
    zero = client.post(
        "/api/movements",
        json={
            "item_id": item,
            "movement_type": "ADJUST",
            "quantity": 0,
            "destination_box_id": box["id"],
            "source": "API",
        },
    )
    assert zero.status_code == 201, zero.text
    assert stock(box["id"], item) == 0
    with app.database.engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM box_inventory")).scalar() == 0

    # Ajustar una caja vacía crea la fila
    from_zero = client.post(
        "/api/movements",
        json={
            "item_id": item,
            "movement_type": "ADJUST",
            "quantity": 7,
            "destination_box_id": box["id"],
            "source": "API",
        },
    )
    assert from_zero.status_code == 201, from_zero.text
    assert stock(box["id"], item) == 7


def test_adjust_validation(client, helpers):
    make_category, make_item, make_box, _ = helpers
    cat = make_category()
    item = make_item(cat)
    box = make_box()

    # Sin caja
    r = client.post(
        "/api/movements",
        json={"item_id": item, "movement_type": "ADJUST", "quantity": 1, "source": "API"},
    )
    assert r.status_code == 422
    # Con caja de origen
    r = client.post(
        "/api/movements",
        json={
            "item_id": item,
            "movement_type": "ADJUST",
            "quantity": 1,
            "source_box_id": box["id"],
            "destination_box_id": box["id"],
            "source": "API",
        },
    )
    assert r.status_code == 422
    # Negativa
    r = client.post(
        "/api/movements",
        json={
            "item_id": item,
            "movement_type": "ADJUST",
            "quantity": -1,
            "destination_box_id": box["id"],
            "source": "API",
        },
    )
    assert r.status_code == 422
    # En una caja inexistente
    r = client.post(
        "/api/movements",
        json={
            "item_id": item,
            "movement_type": "ADJUST",
            "quantity": 1,
            "destination_box_id": 9999,
            "source": "API",
        },
    )
    assert r.status_code == 404
    # ADD con cantidad 0 sigue rechazado
    r = client.post(
        "/api/movements",
        json={
            "item_id": item,
            "movement_type": "ADD",
            "quantity": 0,
            "destination_box_id": box["id"],
            "source": "API",
        },
    )
    assert r.status_code == 422


def test_merge_items_moves_stock_and_aliases(client, helpers):
    make_category, make_item, make_box, stock = helpers
    cat = make_category()
    keep = make_item(cat, "Pendrive USB")
    dup = make_item(cat, "Pendrive usb 32G")
    box1 = make_box("Caja 1")
    box2 = make_box("Caja 2")

    client.post(
        f"/api/items/{dup}/aliases", json={"alias": "memoria usb"}
    )

    for item_id, box_id, qty in ((keep, box1["id"], 1), (dup, box1["id"], 3), (dup, box2["id"], 2)):
        r = client.post(
            "/api/movements",
            json={
                "item_id": item_id,
                "movement_type": "ADD",
                "quantity": qty,
                "destination_box_id": box_id,
                "source": "API",
            },
        )
        assert r.status_code == 201, r.text

    merged = client.post(f"/api/items/{dup}/merge", json={"into_item_id": keep})
    assert merged.status_code == 200, merged.text
    body = merged.json()
    assert body["into_item_id"] == keep
    assert body["merged_item_id"] == dup
    assert body["quantity_moved"] == 5
    assert body["boxes_merged"] == 2

    assert stock(box1["id"], keep) == 4
    assert stock(box2["id"], keep) == 2
    assert stock(box1["id"], dup) == 0

    keep_detail = client.get(f"/api/items/{keep}").json()
    assert keep_detail["total_quantity"] == 6
    assert "memoria usb" in keep_detail["aliases"]
    assert "pendrive usb 32g" in keep_detail["aliases"]

    # El artículo fusionado queda inactivo y no se puede fusionar dos veces
    dup_detail = client.get(f"/api/items/{dup}").json()
    assert dup_detail["active"] is False
    again = client.post(f"/api/items/{dup}/merge", json={"into_item_id": keep})
    assert again.status_code == 409
    # No se puede fusionar consigo mismo
    self_merge = client.post(f"/api/items/{keep}/merge", json={"into_item_id": keep})
    assert self_merge.status_code == 409
    # Los movimientos históricos apuntan al artículo que sobrevive
    with app.database.engine.connect() as conn:
        assert conn.execute(
            text("SELECT count(*) FROM movements WHERE item_id = :i"), {"i": dup}
        ).scalar() == 0
        assert conn.execute(
            text("SELECT count(*) FROM movements WHERE item_id = :i"), {"i": keep}
        ).scalar() == 3


def test_create_item_warns_about_similar(client, helpers):
    make_category, _, _, _ = helpers
    cat = make_category()

    first = client.post("/api/items", json={"name": "Pendrive USB", "category_id": cat})
    assert first.status_code == 201, first.text
    assert first.json()["similar_items"] == []

    second = client.post("/api/items", json={"name": "Pendrive USBB", "category_id": cat})
    assert second.status_code == 201, second.text
    similar = second.json()["similar_items"]
    assert len(similar) == 1
    assert similar[0]["name"] == "Pendrive USB"
    assert similar[0]["similarity"] > 0.45

    listing = client.get("/api/items/similar", params={"name": "pendrve usb"})
    assert listing.status_code == 200, listing.text
    assert any(row["name"] == "Pendrive USB" for row in listing.json())

    # Nada parecido no devuelve avisos
    unrelated = client.get("/api/items/similar", params={"name": "llave allen 4mm"})
    assert unrelated.status_code == 200
    assert unrelated.json() == []


def test_box_contents_and_by_token(client, helpers):
    make_category, make_item, make_box, _ = helpers
    cat = make_category()
    item = make_item(cat)
    box = make_box()

    client.post(
        "/api/movements",
        json={
            "item_id": item,
            "movement_type": "ADD",
            "quantity": 4,
            "destination_box_id": box["id"],
            "source": "HA",
        },
    )

    contents = client.get(f"/api/boxes/{box['id']}/contents")
    assert contents.status_code == 200, contents.text
    body = contents.json()
    assert body["total_units"] == 4
    assert body["items"][0]["quantity"] == 4

    by_token = client.get(f"/api/boxes/by-token/{box['token']}")
    assert by_token.status_code == 200, by_token.text
    assert by_token.json()["box"]["code"] == box["code"]

    assert client.get("/api/boxes/by-token/no-existe").status_code == 404


def test_box_by_nfc_tag(client, helpers, monkeypatch):
    make_category, make_item, _, _ = helpers
    cat = make_category()
    item = make_item(cat)
    tag = "04A1B2C3D4E5F6"
    created = client.post(
        "/api/boxes",
        json={
            "description": "Caja con etiqueta",
            "location": "Estantería",
            "nfc_tag": tag,
        },
    )
    assert created.status_code == 201, created.text
    box = created.json()

    client.post(
        "/api/movements",
        json={
            "item_id": item,
            "movement_type": "ADD",
            "quantity": 2,
            "destination_box_id": box["id"],
            "source": "NFC",
        },
    )

    response = client.get(f"/api/boxes/by-nfc-tag/{tag}")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["box"]["id"] == box["id"]
    assert body["box"]["code"] == box["code"]
    assert body["box"]["description"] == "Caja con etiqueta"
    assert body["box"]["location"] == "Estantería"
    assert body["box"]["nfc_tag"] == tag
    assert body["total_units"] == 2
    assert body["items"][0]["item_id"] == item
    assert body["items"][0]["quantity"] == 2

    unknown = client.get("/api/boxes/by-nfc-tag/NO-EXISTE")
    assert unknown.status_code == 404
    assert "NFC tag" in unknown.json()["detail"]

    monkeypatch.setenv("API_TOKEN", "secret123")
    unauthorized = client.get(f"/api/boxes/by-nfc-tag/{tag}")
    assert unauthorized.status_code == 401
    assert unauthorized.json()["detail"] == "Invalid or missing API key."


def test_search_by_trigram(client, helpers):
    make_category, _, _, _ = helpers
    cat = make_category()
    client.post("/api/items", json={"name": "Pendrive USB", "category_id": cat})
    client.post("/api/items", json={"name": "Martillo", "category_id": cat})

    response = client.get("/api/items", params={"q": "pendrive"})
    assert response.status_code == 200, response.text
    names = [row["name"] for row in response.json()]
    assert "Pendrive USB" in names
    assert "Martillo" not in names


def test_movements_list_filters_by_box(client, helpers):
    make_category, make_item, make_box, _ = helpers
    cat = make_category()
    item = make_item(cat)
    box = make_box()

    client.post(
        "/api/movements",
        json={
            "item_id": item,
            "movement_type": "ADD",
            "quantity": 1,
            "destination_box_id": box["id"],
            "source": "WEB",
        },
    )

    response = client.get("/api/movements", params={"box_id": box["id"]})
    assert response.status_code == 200, response.text
    assert len(response.json()) == 1
    assert response.headers["X-Total-Count"] == "1"


def test_movements_filter_by_since_accepts_iso_datetime(client, helpers):
    make_category, make_item, make_box, _ = helpers
    cat = make_category()
    item = make_item(cat)
    box = make_box()

    client.post(
        "/api/movements",
        json={
            "item_id": item,
            "movement_type": "ADD",
            "quantity": 1,
            "destination_box_id": box["id"],
            "source": "WEB",
        },
    )

    past = client.get(
        "/api/movements", params={"since": "2020-01-01T00:00:00+00:00"}
    )
    assert past.status_code == 200, past.text
    assert len(past.json()) == 1

    future = client.get(
        "/api/movements", params={"since": "2999-01-01T00:00:00+00:00"}
    )
    assert future.status_code == 200, future.text
    assert future.json() == []

    garbage = client.get("/api/movements", params={"since": "ayer"})
    assert garbage.status_code == 422


def test_box_without_tag_can_receive_items_and_get_tag_later(client, helpers):
    make_category, make_item, make_box, stock = helpers
    cat = make_category()
    item = make_item(cat)
    box = make_box()
    assert box["nfc_tag"] is None

    # Sin tag se puede operar por código: el servicio no lo necesita
    add = client.post(
        "/api/movements",
        json={
            "item_id": item,
            "movement_type": "ADD",
            "quantity": 2,
            "destination_box_id": box["id"],
            "source": "API",
        },
    )
    assert add.status_code == 201
    assert stock(box["id"], item) == 2

    # El tag se asigna después
    patched = client.patch(
        f"/api/boxes/{box['id']}", json={"nfc_tag": "04AABBCCDDEE80"}
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["nfc_tag"] == "04AABBCCDDEE80"

    # Un mismo tag no puede estar en dos cajas
    other = make_box("Otra caja")
    conflict = client.patch(
        f"/api/boxes/{other['id']}", json={"nfc_tag": "04AABBCCDDEE80"}
    )
    assert conflict.status_code == 409
