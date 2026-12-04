"""Run the vision reference questions end-to-end and save the transcript.

Run: uv run python scripts/run_vision_check.py
"""

from __future__ import annotations

import pathlib
import sys
import time

from zabbot.agent.agent import Agent
from zabbot.config import Settings
from zabbot.llm.client import LLMClient
from zabbot.zabbix.client import ZabbixClient

QUESTIONS = [
    "Что сейчас сломано? Какие проблемы открыты?",
    "Покажи состояние хоста zabbix-agent.",
    "Какие хосты входят в группу Linux servers?",
    "Покажи график CPU по zabbix-agent за последние 24 часа.",
    "Как менялась свободная память на zabbix-agent за неделю?",
    "Какие триггеры срабатывали за последние 3 дня?",
    "Что находилось в обслуживании (maintenance) сегодня?",
    "Какой хост сейчас самый нагруженный по CPU?",
    "Покажи алерты высокой важности за сутки по группе Linux servers.",
    "Сравни сетевой трафик zabbix-agent сегодня и вчера.",
    "Были ли перезагрузки хостов за последнюю неделю?",
    "Почему упал сервис billing?",
]


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    settings = Settings()  # type: ignore[call-arg]
    out = pathlib.Path(f"dev/vision_run_{settings.llm_model.replace(':', '_')}.md")
    lines: list[str] = [f"# Прогон эталонных вопросов, модель {settings.llm_model}\n"]

    with ZabbixClient(settings.zabbix_url, token=settings.zabbix_token) as zabbix, LLMClient(
        settings.llm_base_url,
        settings.llm_api_key or "ollama",
        settings.llm_model or "unknown",
    ) as llm:
        for number, question in enumerate(QUESTIONS, 1):
            calls: list[str] = []

            def on_tool(name: str, args: str, result: str, reused: bool = False) -> None:
                calls.append(f"{name}({args})")

            agent = Agent(zabbix, llm, on_tool=on_tool)
            started = time.perf_counter()
            try:
                answer = agent.run(question)
            except Exception as exc:  # noqa: BLE001
                answer = f"ERROR: {type(exc).__name__}: {exc}"
            elapsed = time.perf_counter() - started

            print(f"[{number}/12] {question} — {elapsed:.0f}s")
            lines.append(f"\n## {number}. {question}\n")
            lines.append(f"**Инструменты:** {', '.join(calls) or '—'}\n")
            lines.append(f"**Ответ ({elapsed:.0f}s):**\n\n{answer}\n")

    out.write_text("\n".join(lines), encoding="utf-8")
    print(f"saved to {out}")


if __name__ == "__main__":
    main()
