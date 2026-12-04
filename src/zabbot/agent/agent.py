"""Tool-calling agent: LLM decides which Zabbix data to fetch."""

from __future__ import annotations

import json
from typing import Any, Callable

from ..llm.client import LLMClient
from ..zabbix.client import ZabbixClient
from . import tools

SYSTEM_PROMPT = """Ты — ассистент по мониторингу инфраструктуры.

У тебя есть инструменты для чтения данных из Zabbix: хосты, проблемы, метрики и история.
Правила:
1. Сначала получи данные инструментами, потом отвечай. Не выдумывай значения.
2. Если хоста или метрики нет — скажи об этом прямо, не подставляй похожие.
3. Отвечай на языке пользователя, коротко и по делу. Указывай единицы измерения.
4. Логи приложений в Zabbix не хранятся — если спрашивают о них, так и скажи.
5. Не вызывай один и тот же инструмент дважды с одинаковыми аргументами.
"""

ToolCallback = Callable[[str, str, str], None]


class Agent:
    def __init__(
        self,
        zabbix: ZabbixClient,
        llm: LLMClient,
        *,
        max_steps: int = 8,
        on_tool: ToolCallback | None = None,
    ) -> None:
        self._zabbix = zabbix
        self._llm = llm
        self._max_steps = max_steps
        self._on_tool = on_tool

    def run(self, question: str, history: list[dict[str, Any]] | None = None) -> str:
        messages: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]
        if history:
            messages.extend(history)
        messages.append({"role": "user", "content": question})

        for _ in range(self._max_steps):
            message = self._llm.chat(messages, tools.tool_definitions())

            tool_calls = message.get("tool_calls") or []
            if not tool_calls:
                return (message.get("content") or "").strip()

            messages.append(
                {
                    "role": "assistant",
                    "content": message.get("content") or "",
                    "tool_calls": [
                        {
                            "id": call["id"],
                            "type": "function",
                            "function": call["function"],
                        }
                        for call in tool_calls
                    ],
                }
            )

            for call in tool_calls:
                name = call["function"]["name"]
                arguments = call["function"].get("arguments") or "{}"
                result = tools.execute(name, arguments, self._zabbix)
                if self._on_tool:
                    self._on_tool(name, arguments, result)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "content": result,
                    }
                )

        return "Не удалось получить ответ за отведённое число шагов."


def _short(text: str, limit: int = 200) -> str:
    return text if len(text) <= limit else text[:limit] + "…"


__all__ = ["Agent", "_short"]
