"""Minimal client for OpenAI-compatible chat completions APIs."""

from __future__ import annotations

from typing import Any

import httpx


class LLMError(RuntimeError):
    """Raised when the provider returns an error."""


class LLMClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        *,
        timeout: float = 600.0,
        temperature: float = 0.2,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._temperature = temperature
        self._http = httpx.Client(
            timeout=timeout,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
        )

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "LLMClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @property
    def model(self) -> str:
        return self._model

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        *,
        max_tokens: int = 1200,
    ) -> dict[str, Any]:
        """Send a chat request and return the assistant message dict.

        The returned message has ``content`` (str | None) and, if the model
        decided to call tools, ``tool_calls``.
        """
        payload: dict[str, Any] = {
            "model": self._model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": self._temperature,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        response = self._http.post(f"{self._base_url}/chat/completions", json=payload)

        if response.status_code >= 400:
            raise LLMError(
                f"LLM request failed: HTTP {response.status_code} {response.text[:500]}"
            )

        data = response.json()
        choices = data.get("choices") or []
        if not choices:
            raise LLMError(f"LLM returned no choices: {data}")
        return choices[0]["message"]
