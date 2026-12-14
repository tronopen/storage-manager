"""Shared test configuration.

The API reads `API_TOKEN` from the environment on every request. The container
running the tests has that variable set (from the production .env), so it is
removed by default here to keep endpoint tests from receiving unexpected 401s.
Auth tests set it explicitly with monkeypatch. HA SSO env vars are cleared too
so tests never talk to a real Home Assistant.
"""

import pytest


@pytest.fixture(autouse=True)
def _no_api_token(monkeypatch):
    monkeypatch.delenv("API_TOKEN", raising=False)
    monkeypatch.delenv("HA_URL", raising=False)
    monkeypatch.delenv("HA_CLIENT_ID", raising=False)
    monkeypatch.delenv("HA_REDIRECT_URI", raising=False)
    monkeypatch.delenv("HA_INTERNAL_URL", raising=False)
    from app.web import auth as web_auth

    web_auth.reset_rate_limits()
    yield
    web_auth.reset_rate_limits()