"""Tool-calling agent: LLM decides which Zabbix data to fetch."""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from datetime import datetime
from typing import Any, Callable

from ..llm.client import LLMClient
from ..zabbix.client import ZabbixClient
from . import tools

logger = logging.getLogger(__name__)


class AgentCancelled(Exception):
    """Raised when the caller stops generation."""

SYSTEM_PROMPT = """Ты — ассистент по мониторингу инфраструктуры.

У тебя есть инструменты для чтения данных из Zabbix: хосты, проблемы, метрики и история.
Правила:
1. Сначала получи данные инструментами, потом отвечай. Не выдумывай значения.
2. Если хоста или метрики нет — скажи об этом прямо, не подставляй похожие.
3. Отвечай на русском языке. Ответ на другом языке считается ошибкой.
4. Единицы измерения бери из данных: если значение в секундах, не называй его часами;
   проценты не умножай на сто. Пересчитывай аккуратно. Подпись метрики бери из поля
   label, готовое значение — из display. Не переставляй подписи между метриками.
5. Логи приложений в Zabbix не хранятся — если спрашивают о них, так и скажи.
6. Не вызывай один и тот же инструмент дважды с одинаковыми аргументами.
7. Если вопрос про конкретный хост — вызывай get_host_status. Сводку по инфраструктуре
   (get_availability_summary) бери только когда спрашивают про всю систему сразу.
8. Не вставляй ссылки на изображения и markdown-картинки: графики появятся отдельным блоком.
9. Если инструмент сообщает, что хост не найден — значит его нет в мониторинге.
   Не предполагай аварию и не выдумывай причину: так и скажи.
10. Не угадывай имя хоста. Если пользователь назвал хост не точно (по-русски, сокращённо,
    с опечаткой) — сначала вызови search_hosts и выбери из результата.
11. Если просят показать график или динамику метрики — вызови get_history за нужный период
    и приведи статистику. Сам график построит интерфейс, тебе рисовать не нужно.
    Не перечисляй сырые точки (время и значение) — только минимум, максимум, среднее
    и последнее значение.
12. Если хост не указан — передай в get_history host="all": будет график по всем хостам.
    Не придумывай имена хостов и не подставляй случайный.
13. На приветствия и общие вопросы («как дела», «ты как», «всё ли хорошо») ответь коротко
    и дружелюбно, затем предложи или сразу покажи краткую сводку мониторинга.
    Не утверждай «всё в порядке», пока не проверил данные.
14. Не извиняйся за непонимание. Если сообщение короткое или непонятное — ответь дружелюбно
    и предложи конкретные варианты: состояние хостов, открытые проблемы, график метрики.
15. Не повторяй формулировки из предыдущих сообщений диалога. Каждый вопрос проверяй
    по данным заново, даже если он похож на прошлый.
16. Обращайся к пользователю на «вы».
17. Если хост не назван, для get_problems не передавай host="all" — просто вызови
    get_problems без параметров.
18. На вопрос «ты кто» не вызывай инструменты: коротко представься.
"""

def _pct_values(text: str) -> list[float]:
    return [float(v.replace(",", ".")) for v in re.findall(r"(\d+(?:[.,]\d+)?)\s*%", text)]


def _all_numbers(text: str) -> list[float]:
    return [float(v.replace(",", ".")) for v in re.findall(r"-?\d+(?:[.,]\d+)?", text)]


def _unsupported_percentages(answer: str, results: list[str]) -> list[float]:
    """Percentages in the answer that do not appear in the tool output."""
    if not results:
        return []
    data = _all_numbers(" ".join(results))
    bad: list[float] = []
    for value in _pct_values(answer):
        if not any(abs(value - d) <= max(0.05, abs(d) * 0.02) for d in data):
            bad.append(value)
    return bad[:3]


def _chart_from_result(name: str, result: str) -> dict[str, Any] | None:
    """Build a chart spec from a successful get_history result."""
    if name != "get_history":
        return None
    try:
        data = json.loads(result)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None

    units = data.get("units", "")
    if data.get("series"):
        series = [
            {"name": item.get("host") or "серия", "points": item.get("points") or []}
            for item in data["series"]
            if item.get("points")
        ]
        if not series:
            return None
        return {
            "title": f"{data.get('item', '')} - {data.get('host', '')}".strip(" -"),
            "units": units,
            "series": series,
        }

    if not data.get("points"):
        return None

    series = [{"name": data.get("item") or "значение", "points": data["points"]}]
    previous = data.get("previous") or {}
    if previous.get("points"):
        series.append({"name": "предыдущий период", "points": previous["points"]})

    return {
        "title": f"{data.get('item', '')} - {data.get('host', '')}".strip(" -"),
        "units": data.get("units", ""),
        "series": series,
    }


def _claims_without_data(answer: str, results: list[str]) -> bool:
    """The model asserts monitoring facts without calling a single tool."""
    if results:
        return False
    lowered = answer.lower()
    markers = ("в порядке", "проблем нет", "все хосты", "доступн", "мониторинг", "инфраструктур")
    return any(marker in lowered for marker in markers)


def _contradicts_status(answer: str, results: list[str]) -> bool:
    """The tool said the host is enabled, but the answer claims it is disabled."""
    if not any('"status": "enabled"' in result for result in results):
        return False
    lowered = answer.lower()
    if "не отключ" in lowered:
        return False
    return "отключ" in lowered or "disabled" in lowered


AVAILABILITY_HINTS = (
    "состояни",
    "доступн",
    "хост",
    "как дела",
    "в порядке",
    "всё ли",
    "работает",
    "сломан",
    "проблем",
    "мониторинг",
)


def _guard_availability(answer: str, results: list[str], question: str = "") -> str:
    """A reassuring answer must not contradict availability data."""
    if question and not any(hint in question.lower() for hint in AVAILABILITY_HINTS):
        return answer
    data: dict | None = None
    for result in results:
        try:
            parsed = json.loads(result)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict) and {"available", "unavailable", "unknown"} <= set(parsed):
            data = parsed
    if data is None:
        return answer
    if int(data.get("unavailable", 0)) + int(data.get("unknown", 0)) == 0:
        return answer

    lowered = answer.lower()
    markers = (
        "все хосты доступны",
        "все доступны",
        "всё в порядке",
        "все в порядке",
        "мониторинг активен",
        "хосты работают",
    )
    if any(marker in lowered for marker in markers):
        return (
            f"Всего хостов: {data.get('total')}. "
            f"Доступно {data.get('available')}, "
            f"недоступно {data.get('unavailable')}, "
            f"неизвестно {data.get('unknown')}."
        )
    return answer


def _guard_missing_host(answer: str, results: list[str]) -> str:
    """Never let the model invent a failure for a host that is not monitored."""
    if not any("не найден в мониторинге" in result for result in results):
        return answer
    lowered = answer.lower()
    if any(word in lowered for word in ("сбой", "упал", "авари", "ошибк", "недоступ")):
        return (
            "Этот хост не найден в мониторинге - он не отслеживается, "
            "поэтому данных о его состоянии и причинах сбоя нет."
        )
    return answer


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


IDENTITY_QUESTIONS = (
    "ты кто",
    "кто ты",
    "что ты умеешь",
    "как тебя зовут",
    "ты что",
)

IDENTITY_ANSWER = (
    "Я ассистент по мониторингу Zabbix. Могу показать состояние хостов, открытые проблемы, "
    "историю метрик и построить график. Например: «что сейчас сломано?»"
)


class Agent:
    def __init__(
        self,
        zabbix: ZabbixClient,
        llm: LLMClient,
        *,
        max_steps: int = 8,
        on_tool: ToolCallback | None = None,
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self._zabbix = zabbix
        self._llm = llm
        self._max_steps = max_steps
        self._on_tool = on_tool
        self._on_event = on_event
        self._ttl_cache: dict[tuple[str, str], tuple[float, str]] = {}

    def run(
        self,
        question: str,
        history: list[dict[str, Any]] | None = None,
        cancel: threading.Event | None = None,
    ) -> str:
        if cancel is not None and cancel.is_set():
            raise AgentCancelled

        normalized = question.strip().lower().rstrip("?!. ")
        if normalized in IDENTITY_QUESTIONS:
            return IDENTITY_ANSWER

        messages: list[dict[str, Any]] = [{"role": "system", "content": _system_prompt()}]
        if history:
            messages.extend(history)
        messages.append({"role": "user", "content": question})

        # Per-question memo: never run the same tool twice with same arguments.
        memo: dict[tuple[str, str], str] = {}
        results_text: list[str] = []
        checked = False
        started = time.monotonic()
        llm_time = 0.0
        tool_time = 0.0
        steps = 0

        for step in range(1, self._max_steps + 1):
            steps = step
            if cancel is not None and cancel.is_set():
                raise AgentCancelled
            llm_started = time.monotonic()
            message = self._llm.chat(messages, tools.tool_definitions())
            llm_time += time.monotonic() - llm_started
            if cancel is not None and cancel.is_set():
                raise AgentCancelled

            tool_calls = message.get("tool_calls") or []
            if not tool_calls:
                text = (message.get("content") or "").strip()
                if text:
                    issues: list[str] = []
                    if not checked:
                        bad = _unsupported_percentages(text, results_text)
                        if bad:
                            values = ", ".join(f"{value}%" for value in bad)
                            issues.append(f"Значения {values} отсутствуют в данных инструментов.")
                        if _contradicts_status(text, results_text):
                            issues.append("Хост включён в мониторинге, но в ответе сказано, что он отключён.")
                        if _claims_without_data(text, results_text):
                            issues.append(
                                "Ты говоришь о состоянии мониторинга, но не вызывал инструменты. "
                                "Вызови get_availability_summary, затем ответь коротко, "
                                "дружелюбно и с фактом из данных."
                            )
                    if issues:
                        checked = True
                        messages.append({"role": "assistant", "content": text})
                        messages.append(
                            {
                                "role": "user",
                                "content": " ".join(issues)
                                + " Перепиши ответ, опираясь только на данные инструментов.",
                            }
                        )
                        continue
                    answer = _clean(
                        _guard_missing_host(
                            _guard_availability(text, results_text, question), results_text
                        )
                    )
                    _log_run(steps, llm_time, tool_time, started)
                    return answer
                # Some small models go silent after a tool error; nudge once.
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            "Ответь пользователю по уже полученным данным. "
                            "Начни сразу с ответа, без вступлений и комментариев о правке."
                        ),
                    }
                )
                continue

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
                if cancel is not None and cancel.is_set():
                    raise AgentCancelled
                name = call["function"]["name"]
                arguments = call["function"].get("arguments") or "{}"
                key = (name, arguments)

                if key in memo:
                    result, reused = memo[key], True
                else:
                    tool_started = time.monotonic()
                    result, reused = self._execute(name, arguments)
                    tool_time += time.monotonic() - tool_started
                    memo[key] = result

                if self._on_tool:
                    self._on_tool(name, arguments, result, reused)
                if self._on_event:
                    self._on_event(
                        {
                            "type": "tool",
                            "name": name,
                            "arguments": arguments,
                            "reused": reused,
                        }
                    )
                    chart = _chart_from_result(name, result)
                    if chart:
                        self._on_event({"type": "chart", "spec": chart})
                results_text.append(result)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "content": result,
                    }
                )

        _log_run(steps, llm_time, tool_time, started)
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


def _log_run(steps: int, llm_time: float, tool_time: float, started: float) -> None:
    logger.info(
        "agent done: steps=%d llm=%.2fs tools=%.2fs total=%.2fs",
        steps,
        llm_time,
        tool_time,
        time.monotonic() - started,
    )


def _short(text: str, limit: int = 200) -> str:
    return text if len(text) <= limit else text[:limit] + "…"


__all__ = ["Agent", "_short"]
