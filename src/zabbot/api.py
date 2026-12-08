"""HTTP API for zabbot: SSE chat endpoint and a small login flow.

Run: uv run uvicorn zabbot.api:app --port 8000
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import secrets
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    RedirectResponse,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .agent.agent import Agent
from .config import Settings
from .llm.client import LLMClient
from .zabbix.client import ZabbixClient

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
    history: list[dict[str, Any]] = Field(default_factory=list)


class LoginRequest(BaseModel):
    username: str
    password: str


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


def _valid_session(value: str | None, secret: str) -> bool:
    if not value:
        return False
    try:
        raw = base64.urlsafe_b64decode(value.encode()).decode()
        username, expiry, signature = raw.rsplit("|", 2)
        if int(expiry) < time.time():
            return False
    except Exception:  # noqa: BLE001 - malformed cookie
        return False
    return hmac.compare_digest(signature, _sign(f"{username}|{expiry}", secret))


@app.middleware("http")
async def session_auth(request: Request, call_next: Any) -> Any:
    path = request.url.path
    if path in PUBLIC_PATHS or path.startswith("/vendor/"):
        return await call_next(request)

    settings = Settings()  # type: ignore[call-arg]
    if not settings.app_password:
        return JSONResponse({"detail": "APP_PASSWORD is not set in .env"}, status_code=503)

    if _valid_session(request.cookies.get(COOKIE_NAME), _secret(settings)):
        return await call_next(request)

    if path == "/":
        return RedirectResponse("/login", status_code=303)
    return JSONResponse({"detail": "Not authenticated"}, status_code=401)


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
async def chat(request: ChatRequest) -> StreamingResponse:
    settings = Settings()  # type: ignore[call-arg]
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[str | None] = asyncio.Queue()
    history = request.history[-10:]

    def emit(event: dict[str, Any]) -> None:
        loop.call_soon_threadsafe(queue.put_nowait, _sse(event))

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
                answer = agent.run(request.message, history=history)
                emit({"type": "answer", "text": answer})
        except Exception as exc:  # noqa: BLE001 - report to the client
            emit({"type": "error", "message": f"{type(exc).__name__}: {exc}"})
        finally:
            loop.call_soon_threadsafe(queue.put_nowait, None)

    loop.run_in_executor(None, work)

    async def stream() -> Any:
        while True:
            item = await queue.get()
            if item is None:
                break
            yield item
        yield _sse({"type": "done"})

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
