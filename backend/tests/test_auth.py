import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.database import get_db

class FakeDB:
    def commit(self): pass
    def rollback(self): pass
    def execute(self, query): pass

@pytest.fixture
def db():
    return FakeDB()

@pytest.fixture
def client(db):
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()

def test_health_without_api_token(client, monkeypatch):
    monkeypatch.delenv("API_TOKEN", raising=False)
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"

def test_health_with_api_token(client, monkeypatch):
    monkeypatch.setenv("API_TOKEN", "secret123")
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"

def test_api_without_api_token_defined(client, monkeypatch):
    monkeypatch.delenv("API_TOKEN", raising=False)
    from app.services import category_service
    monkeypatch.setattr(category_service, "get_categories", lambda db: [])
    response = client.get("/api/categories")
    assert response.status_code != 401

def test_api_with_api_token_missing_header(client, monkeypatch):
    monkeypatch.setenv("API_TOKEN", "secret123")
    from app.services import category_service
    monkeypatch.setattr(category_service, "get_categories", lambda db: [])
    response = client.get("/api/categories")
    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid or missing API key."

def test_api_with_api_token_wrong_header(client, monkeypatch):
    monkeypatch.setenv("API_TOKEN", "secret123")
    from app.services import category_service
    monkeypatch.setattr(category_service, "get_categories", lambda db: [])
    response = client.get("/api/categories", headers={"X-API-Key": "wrong"})
    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid or missing API key."

def test_api_with_api_token_correct_header(client, monkeypatch):
    monkeypatch.setenv("API_TOKEN", "secret123")
    from app.services import category_service
    monkeypatch.setattr(category_service, "get_categories", lambda db: [])
    response = client.get("/api/categories", headers={"X-API-Key": "secret123"})
    assert response.status_code == 200
