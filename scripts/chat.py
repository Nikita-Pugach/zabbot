"""Console chat with the Zabbix agent.

One-shot:  uv run python scripts/chat.py "что сейчас сломано?"
REPL:      uv run python scripts/chat.py
"""

from __future__ import annotations

import sys

from zabbot.agent.agent import Agent
from zabbot.config import Settings
from zabbot.llm.client import LLMClient, LLMError
from zabbot.zabbix.client import ZabbixClient


def show_tool(name: str, arguments: str, result: str, reused: bool = False) -> None:
    preview = result if len(result) <= 160 else result[:160] + "…"
    marker = " (cached)" if reused else ""
    print(f"  [tool] {name}({arguments}){marker}")
    print(f"         -> {preview}")


def main() -> None:
    settings = Settings()  # type: ignore[call-arg]

    if not settings.llm_api_key:
        raise SystemExit("LLM_API_KEY is not set in .env")

    with ZabbixClient(settings.zabbix_url, token=settings.zabbix_token) as zabbix, LLMClient(
        settings.llm_base_url,
        settings.llm_api_key,
        settings.llm_model or "unknown",
    ) as llm:
        agent = Agent(zabbix, llm, on_tool=show_tool)

        question = " ".join(sys.argv[1:]).strip()
        if question:
            _ask(agent, question)
            return

        print("Чат с Zabbix. Пустая строка — выход.\n")
        history: list[dict] = []
        while True:
            try:
                line = input("вы> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not line:
                break
            answer = _ask(agent, line)
            history.extend(
                [
                    {"role": "user", "content": line},
                    {"role": "assistant", "content": answer},
                ]
            )


def _ask(agent: Agent, question: str) -> str:
    print(f"\nвы> {question}\n")
    try:
        answer = agent.run(question)
    except LLMError as exc:
        print(f"ошибка LLM: {exc}")
        return ""
    print(f"\nагент> {answer}\n")
    return answer


if __name__ == "__main__":
    main()
