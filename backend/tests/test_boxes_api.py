from types import SimpleNamespace
from datetime import datetime, timezone
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from app.database import get_db
from app.main import app
from app.services import box_service


class FakeDB:
    """Sesión falsa: registra commit/rollback sin tocar PostgreSQL."""

    def __init__(self):
        self.committed = False
        self.rolled_back = False

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True


@pytest.fixture
def db():
    return FakeDB()


@pytest.fixture
def client(db):
    app.dependency_overrides[get_db] = lambda: db

    with TestClient(app) as test_client:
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


def duplicate_nfc_error():
    return IntegrityError(
        "INSERT INTO boxes",
        {},
        Exception("duplicate key value violates unique constraint"),
    )


def test_create_box_returns_201(client, monkeypatch):
    monkeypatch.setattr(
        box_service,
        "create_box",
        lambda db, data: make_box(),
    )

    response = client.post(
        "/api/boxes",
        json={"description": "Material de red", "location": "Trastero"},
    )

    assert response.status_code == 201
    assert response.json()["code"] == "CAJ-001"


def test_create_box_duplicate_returns_409(client, db, monkeypatch):
    def boom(session, data):
        raise duplicate_nfc_error()

    monkeypatch.setattr(box_service, "create_box", boom)

    response = client.post(
        "/api/boxes",
        json={"description": "Duplicada", "nfc_tag": "NFC-001"},
    )

    assert response.status_code == 409
    assert db.rolled_back is True


def test_list_boxes_returns_active_boxes(client, monkeypatch):
    monkeypatch.setattr(
        box_service,
        "get_boxes",
        lambda db, include_inactive=False: [make_box()],
    )

    response = client.get("/api/boxes")

    assert response.status_code == 200
    assert len(response.json()) == 1
    assert response.json()[0]["active"] is True


def test_list_boxes_passes_include_inactive(client, monkeypatch):
    received = {}

    def fake_get_boxes(session, include_inactive=False):
        received["include_inactive"] = include_inactive
        return [make_box(), make_box(id=2, code="CAJ-002", active=False)]

    monkeypatch.setattr(box_service, "get_boxes", fake_get_boxes)

    response = client.get("/api/boxes?include_inactive=true")

    assert response.status_code == 200
    assert received["include_inactive"] is True
    assert len(response.json()) == 2


def test_read_box_returns_404_when_missing(client, monkeypatch):
    monkeypatch.setattr(box_service, "get_box", lambda db, box_id: None)

    response = client.get("/api/boxes/999")

    assert response.status_code == 404


def test_read_box_returns_200(client, monkeypatch):
    monkeypatch.setattr(box_service, "get_box", lambda db, box_id: make_box())

    response = client.get("/api/boxes/1")

    assert response.status_code == 200
    assert response.json()["id"] == 1


def test_update_box_returns_200(client, monkeypatch):
    box = make_box()

    def fake_update(session, current, data):
        current.location = data.location
        return current

    monkeypatch.setattr(box_service, "get_box", lambda db, box_id: box)
    monkeypatch.setattr(box_service, "update_box", fake_update)

    response = client.patch("/api/boxes/1", json={"location": "Garaje"})

    assert response.status_code == 200
    assert response.json()["location"] == "Garaje"


def test_update_box_returns_404_when_missing(client, monkeypatch):
    monkeypatch.setattr(box_service, "get_box", lambda db, box_id: None)

    response = client.patch("/api/boxes/999", json={"location": "Garaje"})

    assert response.status_code == 404


def test_update_box_duplicate_nfc_returns_409(client, db, monkeypatch):
    def boom(session, box, data):
        raise duplicate_nfc_error()

    monkeypatch.setattr(box_service, "get_box", lambda session, box_id: make_box())
    monkeypatch.setattr(box_service, "update_box", boom)

    response = client.patch("/api/boxes/1", json={"nfc_tag": "NFC-001"})

    assert response.status_code == 409
    assert db.rolled_back is True


def test_deactivate_box_returns_204(client, db, monkeypatch):
    box = make_box()

    monkeypatch.setattr(box_service, "get_box", lambda session, box_id: box)

    response = client.delete("/api/boxes/1")

    assert response.status_code == 204
    assert box.active is False
    assert db.committed is True
