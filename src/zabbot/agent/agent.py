"""Tool-calling agent: LLM decides which Zabbix data to fetch."""

from __future__ import annotations

import json
import re
import time
from datetime import datetime
from typing import Any, Callable

from ..llm.client import LLMClient
from ..zabbix.client import ZabbixClient
from . import tools

SYSTEM_PROMPT = """Ты — ассистент по мониторингу инфраструктуры.

У тебя есть инструменты для чтения данных из Zabbix: хосты, проблемы, метрики и история.
Правила:
1. Сначала получи данные инструментами, потом отвечай. Не выдумывай значения.
2. Если хоста или метрики нет — скажи об этом прямо, не подставляй похожие.
3. Отвечай на русском языке. Ответ на другом языке считается ошибкой.
4. Единицы измерения бери из данных: если значение в секундах, не называй его часами;
   проценты не умножай на сто. Пересчитывай аккуратно.
5. Логи приложений в Zabbix не хранятся — если спрашивают о них, так и скажи.
6. Не вызывай один и тот же инструмент дважды с одинаковыми аргументами.
7. Если вопрос про конкретный хост — вызывай get_host_status. Сводку по инфраструктуре
   (get_availability_summary) бери только когда спрашивают про всю систему сразу.
8. Не вставляй ссылки на изображения и markdown-картинки: графики появятся отдельным блоком.
"""

def _clean(text: str) -> str:
    """Strip invented image links and never return an empty answer."""
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    text = re.sub(r"https?://\S+\.(?:png|jpe?g|gif|svg|webp)\b", "", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text or "Не удалось сформировать ответ. Уточните вопрос."


def _system_prompt() -> str:
    """System prompt plus the current time: the model has no clock of its own."""
    now = datetime.now().astimezone()
    return (
        SYSTEM_PROMPT
        + f"\nТекущие дата и время: {now.strftime('%Y-%m-%dT%H:%M')} "
        + f"(часовой пояс {now.strftime('%z')}). "
        + "Опирайся на них, когда пользователь говорит «сегодня», «вчера», "
        + "«за последний час» и т.п."
    )


ToolCallback = Callable[[str, str, str, bool], None]

# Results that rarely change during a session, cached across questions.
CACHEABLE_TOOLS = {"search_hosts"}
CACHE_TTL_SECONDS = 30.0
CACHE_MAX_ENTRIES = 200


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
        self._ttl_cache: dict[tuple[str, str], tuple[float, str]] = {}

    def run(self, question: str, history: list[dict[str, Any]] | None = None) -> str:
        messages: list[dict[str, Any]] = [{"role": "system", "content": _system_prompt()}]
        if history:
            messages.extend(history)
        messages.append({"role": "user", "content": question})

        # Per-question memo: never run the same tool twice with same arguments.
        memo: dict[tuple[str, str], str] = {}

        for _ in range(self._max_steps):
            message = self._llm.chat(messages, tools.tool_definitions())

            tool_calls = message.get("tool_calls") or []
            if not tool_calls:
                return _clean((message.get("content") or "").strip())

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
                key = (name, arguments)

                if key in memo:
                    result, reused = memo[key], True
                else:
                    result, reused = self._execute(name, arguments)
                    memo[key] = result

                if self._on_tool:
                    self._on_tool(name, arguments, result, reused)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "content": result,
                    }
                )

        return "Не удалось получить ответ за отведённое число шагов."

    def _execute(self, name: str, arguments: str) -> tuple[str, bool]:
        """Run a tool, reusing a recent identical call when it is safe."""
        key = (name, arguments)
        now = time.monotonic()

        if name in CACHEABLE_TOOLS:
            hit = self._ttl_cache.get(key)
            if hit and now - hit[0] < CACHE_TTL_SECONDS:
                return hit[1], True

        result = tools.execute(name, arguments, self._zabbix)

        if name in CACHEABLE_TOOLS:
            if len(self._ttl_cache) >= CACHE_MAX_ENTRIES:
                self._ttl_cache.clear()
            self._ttl_cache[key] = (now, result)

        return result, False


def _short(text: str, limit: int = 200) -> str:
    return text if len(text) <= limit else text[:limit] + "…"


__all__ = ["Agent", "_short"]
