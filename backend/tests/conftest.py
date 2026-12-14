"""Configuración común de los tests.

La API lee `API_TOKEN` del entorno en cada petición. El contenedor donde se
ejecutan los tests tiene esa variable definida (viene del .env de producción),
así que aquí se elimina por defecto para que las pruebas de endpoints no
reciban un 401 inesperado. Los tests de autenticación la fijan con monkeypatch.
"""

import pytest


@pytest.fixture(autouse=True)
def _no_api_token(monkeypatch):
    monkeypatch.delenv("API_TOKEN", raising=False)
