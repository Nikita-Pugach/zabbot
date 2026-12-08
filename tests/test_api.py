"""HTTP layer tests: session auth and public endpoints."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import zabbot.api as api


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_USER", "admin")
    monkeypatch.setenv("APP_PASSWORD", "secret")
    monkeypatch.setenv("APP_SECRET", "test-secret")
    monkeypatch.setenv("ZABBIX_URL", "http://localhost:8080")
    monkeypatch.setenv("ZABBOT_DB", str(tmp_path / "test.db"))
    return TestClient(api.app)


def test_health_is_public(client):
    assert client.get("/health").status_code == 200


def test_login_page_is_public(client):
    assert client.get("/login").status_code == 200


def test_root_redirects_to_login(client):
    response = client.get("/", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/login"


def test_chat_requires_session(client):
    assert client.post("/chat", json={"message": "привет"}).status_code == 401


def test_login_grants_access(client):
    response = client.post("/login", json={"username": "admin", "password": "secret"})
    assert response.status_code == 200
    assert client.get("/").status_code == 200


def test_wrong_password_is_rejected(client):
    response = client.post("/login", json={"username": "admin", "password": "nope"})
    assert response.status_code == 401
    assert client.get("/", follow_redirects=False).status_code == 303


def test_logout_revokes_session(client):
    client.post("/login", json={"username": "admin", "password": "secret"})
    client.post("/logout")
    assert client.get("/", follow_redirects=False).status_code == 303


def test_sessions_require_auth(client):
    assert client.get("/api/sessions").status_code == 401


def test_sessions_list_is_empty_at_first(client):
    client.post("/login", json={"username": "admin", "password": "secret"})
    assert client.get("/api/sessions").json() == []


def test_unknown_session_returns_404(client):
    client.post("/login", json={"username": "admin", "password": "secret"})
    assert client.get("/api/sessions/nope").status_code == 404
    assert client.delete("/api/sessions/nope").status_code == 404


def test_missing_password_blocks(monkeypatch):
    class NoPassword:
        app_user = "admin"
        app_password = None
        app_secret = None

    monkeypatch.setattr(api, "Settings", lambda: NoPassword())
    client = TestClient(api.app)
    assert client.post("/chat", json={"message": "привет"}).status_code == 503
