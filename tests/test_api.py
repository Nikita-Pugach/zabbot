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


def test_security_headers_on_public_endpoints(client):
    for path in ("/health", "/login"):
        response = client.get(path)
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["x-frame-options"] == "DENY"
        assert response.headers["referrer-policy"] == "same-origin"


def test_auth_and_api_responses_are_not_cached(client):
    login_page = client.get("/login")
    assert login_page.headers["cache-control"] == "no-store"

    login = client.post("/login", json={"username": "admin", "password": "secret"})
    assert login.headers["cache-control"] == "no-store"

    sessions = client.get("/api/sessions")
    assert sessions.headers["cache-control"] == "no-store"
    assert sessions.headers["x-content-type-options"] == "nosniff"

    logout = client.post("/logout")
    assert logout.headers["cache-control"] == "no-store"

    chat = client.post("/chat", json={"message": "привет"})
    assert chat.status_code == 401
    assert chat.headers["cache-control"] == "no-store"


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
    assert client.patch("/api/sessions/nope", json={"title": "x"}).status_code == 404


def test_rename_requires_auth(client):
    assert client.patch("/api/sessions/x", json={"title": "x"}).status_code == 401


def test_rename_session(client):
    client.post("/login", json={"username": "admin", "password": "secret"})
    session_id = api.Storage().create_session("admin", "старое")
    response = client.patch(f"/api/sessions/{session_id}", json={"title": "новое"})
    assert response.status_code == 200
    assert response.json()["title"] == "новое"
    assert client.get(f"/api/sessions/{session_id}").json()["title"] == "новое"


def test_rename_rejects_blank_titles(client):
    client.post("/login", json={"username": "admin", "password": "secret"})
    session_id = api.Storage().create_session("admin", "q")
    assert client.patch(f"/api/sessions/{session_id}", json={"title": ""}).status_code == 422
    assert client.patch(f"/api/sessions/{session_id}", json={"title": "   "}).status_code == 422


class FakeResponse:
    def __init__(self, status_code: int) -> None:
        self.status_code = status_code


def test_status_requires_auth(client):
    assert client.get("/api/status").status_code == 401


def test_status_reports_zabbix_down(client, monkeypatch):
    class Down:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def version(self):
            raise RuntimeError("down")

    monkeypatch.setattr(api, "ZabbixClient", Down)
    monkeypatch.setattr(api.httpx, "get", lambda *args, **kwargs: FakeResponse(200))
    client.post("/login", json={"username": "admin", "password": "secret"})
    data = client.get("/api/status").json()
    assert data["zabbix"] is False
    assert data["llm"] is True


def test_status_reports_zabbix_up(client, monkeypatch):
    class Up:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def version(self):
            return "7.0.0"

    monkeypatch.setattr(api, "ZabbixClient", Up)
    monkeypatch.setattr(api.httpx, "get", lambda *args, **kwargs: FakeResponse(200))
    client.post("/login", json={"username": "admin", "password": "secret"})
    data = client.get("/api/status").json()
    assert data["zabbix"] is True
    assert data["version"] == "7.0.0"
    assert data["llm"] is True


def test_status_reports_llm_down(client, monkeypatch):
    class Up:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def version(self):
            return "7.0.0"

    def down(*args, **kwargs):
        raise RuntimeError("down")

    monkeypatch.setattr(api, "ZabbixClient", Up)
    monkeypatch.setattr(api.httpx, "get", down)
    client.post("/login", json={"username": "admin", "password": "secret"})
    data = client.get("/api/status").json()
    assert data["zabbix"] is True
    assert data["llm"] is False


def test_status_reports_rejected_key(client, monkeypatch):
    class Up:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def version(self):
            return "7.0.0"

    monkeypatch.setattr(api, "ZabbixClient", Up)
    monkeypatch.setattr(api.httpx, "get", lambda *args, **kwargs: FakeResponse(401))
    client.post("/login", json={"username": "admin", "password": "secret"})
    assert client.get("/api/status").json()["llm"] is False


def test_missing_password_blocks(monkeypatch):
    class NoPassword:
        app_user = "admin"
        app_password = None
        app_secret = None

    monkeypatch.setattr(api, "Settings", lambda: NoPassword())
    client = TestClient(api.app)
    assert client.post("/chat", json={"message": "привет"}).status_code == 503
