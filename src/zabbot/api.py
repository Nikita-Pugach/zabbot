"""HTTP API for zabbot: SSE chat endpoint and a small login flow.

Run: uv run uvicorn zabbot.api:app --port 8000
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import secrets
import threading
import time
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    RedirectResponse,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .agent.agent import Agent, AgentCancelled
from .config import Settings
from .llm.client import LLMClient
from .storage import Storage
from .zabbix.client import ZabbixClient

logging.basicConfig(
    level=logging.WARNING,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logging.getLogger("zabbot").setLevel(logging.INFO)

app = FastAPI(title="zabbot", version="0.1.0")

WEB_DIR = Path(__file__).resolve().parents[2] / "web"
VENDOR_DIR = WEB_DIR / "vendor"
if VENDOR_DIR.exists():
    app.mount("/vendor", StaticFiles(directory=VENDOR_DIR), name="vendor")

COOKIE_NAME = "zabbot_session"
SESSION_TTL = 7 * 24 * 3600  # one week
PUBLIC_PATHS = {"/health", "/favicon.svg", "/login", "/logout"}


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    session_id: str | None = None
    history: list[dict[str, Any]] = Field(default_factory=list)


class LoginRequest(BaseModel):
    username: str
    password: str


class RenameRequest(BaseModel):
    title: str = Field(min_length=1, max_length=80)


# --- session cookie -------------------------------------------------


def _secret(settings: Settings) -> str:
    return settings.app_secret or f"{settings.app_password}:zabbot"


def _sign(payload: str, secret: str) -> str:
    return hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()


def _make_session(username: str, secret: str) -> str:
    expiry = int(time.time()) + SESSION_TTL
    payload = f"{username}|{expiry}"
    raw = f"{payload}|{_sign(payload, secret)}"
    return base64.urlsafe_b64encode(raw.encode()).decode()


def _session_user(value: str | None, secret: str) -> str | None:
    if not value:
        return None
    try:
        raw = base64.urlsafe_b64decode(value.encode()).decode()
        username, expiry, signature = raw.rsplit("|", 2)
        if int(expiry) < time.time():
            return None
    except Exception:  # noqa: BLE001 - malformed cookie
        return None
    if hmac.compare_digest(signature, _sign(f"{username}|{expiry}", secret)):
        return username
    return None


@app.middleware("http")
async def session_auth(request: Request, call_next: Any) -> Any:
    path = request.url.path
    if path in PUBLIC_PATHS or path.startswith("/vendor/"):
        return await call_next(request)

    settings = Settings()  # type: ignore[call-arg]
    if not settings.app_password:
        return JSONResponse({"detail": "APP_PASSWORD is not set in .env"}, status_code=503)

    user = _session_user(request.cookies.get(COOKIE_NAME), _secret(settings))
    if user is not None:
        request.state.username = user
        return await call_next(request)

    if path == "/":
        return RedirectResponse("/login", status_code=303)
    return JSONResponse({"detail": "Not authenticated"}, status_code=401)


@app.middleware("http")
async def security_headers(request: Request, call_next: Any) -> Any:
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    path = request.url.path
    if path in {"/login", "/logout", "/chat"} or path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


# --- auth routes ----------------------------------------------------


@app.get("/login")
def login_page() -> FileResponse:
    return FileResponse(WEB_DIR / "login.html")


@app.post("/login")
def login(payload: LoginRequest) -> JSONResponse:
    settings = Settings()  # type: ignore[call-arg]
    if not settings.app_password:
        return JSONResponse({"detail": "APP_PASSWORD is not set in .env"}, status_code=503)

    valid = secrets.compare_digest(payload.username, settings.app_user) and (
        secrets.compare_digest(payload.password, settings.app_password)
    )
    if not valid:
        return JSONResponse({"detail": "Неверный логин или пароль"}, status_code=401)

    response = JSONResponse({"ok": True})
    response.set_cookie(
        COOKIE_NAME,
        _make_session(payload.username, _secret(settings)),
        max_age=SESSION_TTL,
        httponly=True,
        samesite="lax",
    )
    return response


@app.post("/logout")
def logout() -> JSONResponse:
    response = JSONResponse({"ok": True})
    response.delete_cookie(COOKIE_NAME)
    return response


# --- application routes ---------------------------------------------


@app.get("/api/sessions")
def list_sessions(request: Request) -> list[dict[str, Any]]:
    return Storage().list_sessions(request.state.username)


@app.get("/api/sessions/{session_id}")
def session_messages(session_id: str, request: Request) -> dict[str, Any]:
    storage = Storage()
    session = storage.get_session(request.state.username, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="session not found")
    return {
        "id": session_id,
        "title": session["title"],
        "messages": storage.get_messages(request.state.username, session_id) or [],
    }


@app.patch("/api/sessions/{session_id}")
def rename_session(
    session_id: str, payload: RenameRequest, request: Request
) -> dict[str, str]:
    title = payload.title.strip()
    if not title:
        raise HTTPException(status_code=422, detail="title must not be empty")
    if not Storage().rename_session(request.state.username, session_id, title):
        raise HTTPException(status_code=404, detail="session not found")
    return {"id": session_id, "title": title[:80]}


@app.delete("/api/sessions/{session_id}")
def delete_session(session_id: str, request: Request) -> dict[str, bool]:
    if not Storage().delete_session(request.state.username, session_id):
        raise HTTPException(status_code=404, detail="session not found")
    return {"ok": True}


@app.get("/api/status")
def status() -> dict[str, Any]:
    settings = Settings()  # type: ignore[call-arg]
    result: dict[str, Any] = {"zabbix": False, "version": "", "llm": False}

    try:
        with ZabbixClient(
            settings.zabbix_url, token=settings.zabbix_token, timeout=3.0
        ) as zabbix:
            result["version"] = zabbix.version()
            result["zabbix"] = True
    except Exception:  # noqa: BLE001 - a status check must never fail the request
        pass

    try:
        response = httpx.get(
            f"{settings.llm_base_url.rstrip('/')}/models",
            headers={"Authorization": f"Bearer {settings.llm_api_key or 'none'}"},
            timeout=2.0,
        )
        result["llm"] = response.status_code == 200
    except Exception:  # noqa: BLE001 - a status check must never fail the request
        pass

    return result


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/info")
def info() -> dict[str, str]:
    settings = Settings()  # type: ignore[call-arg]
    return {
        "provider": settings.llm_provider,
        "model": settings.llm_model or "",
        "zabbix_url": settings.zabbix_url,
    }


@app.get("/favicon.svg")
def favicon() -> FileResponse:
    return FileResponse(WEB_DIR / "favicon.svg", media_type="image/svg+xml")


@app.get("/")
def index() -> FileResponse:
    page = WEB_DIR / "index.html"
    if not page.exists():
        raise HTTPException(status_code=404, detail="UI is not built yet")
    return FileResponse(page)


def _sse(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


@app.post("/chat")
async def chat(payload: ChatRequest, request: Request) -> StreamingResponse:
    settings = Settings()  # type: ignore[call-arg]
    storage = Storage()
    username = getattr(request.state, "username", "")

    session_id = payload.session_id
    if not session_id or storage.get_messages(username, session_id) is None:
        session_id = storage.create_session(username, payload.message)
    storage.add_message(session_id, "user", payload.message)

    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[str | None] = asyncio.Queue()
    history = payload.history[-10:]
    cancelled = threading.Event()

    def emit(event: dict[str, Any]) -> None:
        loop.call_soon_threadsafe(queue.put_nowait, _sse(event))

    emit({"type": "session", "id": session_id})

    def work() -> None:
        try:
            with ZabbixClient(
                settings.zabbix_url, token=settings.zabbix_token
            ) as zabbix, LLMClient(
                settings.llm_base_url,
                settings.llm_api_key or "none",
                settings.llm_model or "unknown",
            ) as llm:
                agent = Agent(zabbix, llm, on_event=emit)
                answer = agent.run(payload.message, history=history, cancel=cancelled)
                if cancelled.is_set():
                    return
                storage.add_message(session_id, "assistant", answer)
                emit({"type": "answer", "text": answer})
        except AgentCancelled:
            pass
        except Exception as exc:  # noqa: BLE001 - report to the client
            emit({"type": "error", "message": f"{type(exc).__name__}: {exc}"})
        finally:
            loop.call_soon_threadsafe(queue.put_nowait, None)

    loop.run_in_executor(None, work)

    async def stream() -> Any:
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                yield item
            yield _sse({"type": "done"})
        finally:
            cancelled.set()

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
