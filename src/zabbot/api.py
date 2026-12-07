"""HTTP API for zabbot: SSE chat endpoint.

Run: uv run uvicorn zabbot.api:app --port 8000
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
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


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    history: list[dict[str, Any]] = Field(default_factory=list)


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
