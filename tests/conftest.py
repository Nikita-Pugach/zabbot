"""Shared fixtures: a stand-in for the Zabbix client (no network, no Docker)."""

from __future__ import annotations

from typing import Any, Callable

import pytest

Handler = Callable[[dict[str, Any] | None], Any]


class FakeClient:
    """Duck-typed replacement for ``ZabbixClient`` returning canned answers."""

    def __init__(self, handlers: dict[str, Any] | None = None) -> None:
        self.handlers: dict[str, Any] = handlers or {}
        self.calls: list[tuple[str, dict[str, Any] | None]] = []

    def call(
        self, method: str, params: dict[str, Any] | None = None, *, authed: bool = True
    ) -> Any:
        self.calls.append((method, params))
        handler = self.handlers.get(method)
        if handler is None:
            return []
        return handler(params) if callable(handler) else handler

    def methods(self) -> list[str]:
        return [method for method, _ in self.calls]


@pytest.fixture
def fake() -> type[FakeClient]:
    return FakeClient
