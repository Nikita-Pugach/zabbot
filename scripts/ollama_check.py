"""Check the local Ollama: plain generation and tool calling.

Run: uv run python scripts/ollama_check.py
"""

from __future__ import annotations

import json
import sys
import time

import httpx

BASE = "http://localhost:11434"
MODEL = "qwen2.5:3b"


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    with httpx.Client(timeout=600.0) as client:
        print("== generation ==")
        started = time.perf_counter()
        response = client.post(
            f"{BASE}/api/generate",
            json={
                "model": MODEL,
                "prompt": "Объясни в двух предложениях, что такое Zabbix.",
                "stream": False,
                "options": {"num_ctx": 4096},
            },
        )
        response.raise_for_status()
        data = response.json()
        print(f"time: {time.perf_counter() - started:.1f}s")
        print(f"answer: {data['response'][:300]}")
        print(
            f"eval: {data['eval_count']} tok at "
            f"{data['eval_count'] / (data['eval_duration'] / 1e9):.1f} tok/s"
        )

        print("\n== tool calling ==")
        tools = [
            {
                "type": "function",
                "function": {
                    "name": "list_hosts",
                    "description": "List all monitored hosts in Zabbix",
                    "parameters": {"type": "object", "properties": {}},
                },
            }
        ]
        started = time.perf_counter()
        response = client.post(
            f"{BASE}/v1/chat/completions",
            json={
                "model": MODEL,
                "messages": [
                    {"role": "user", "content": "Какие хосты мониторятся? Используй инструмент."}
                ],
                "tools": tools,
                "tool_choice": "auto",
            },
        )
        response.raise_for_status()
        message = response.json()["choices"][0]
        print(f"time: {time.perf_counter() - started:.1f}s")
        print(f"finish_reason: {message.get('finish_reason')}")
        print(json.dumps(message["message"], ensure_ascii=False)[:600])

        print("\n== russian system prompt ==")
        started = time.perf_counter()
        response = client.post(
            f"{BASE}/v1/chat/completions",
            json={
                "model": MODEL,
                "messages": [
                    {
                        "role": "system",
                        "content": "Ты ассистент по мониторингу. Отвечай ТОЛЬКО на русском языке, кратко.",
                    },
                    {"role": "user", "content": "Что такое Zabbix? Два предложения."},
                ],
            },
        )
        response.raise_for_status()
        answer = response.json()["choices"][0]["message"]["content"]
        print(f"time: {time.perf_counter() - started:.1f}s")
        print(f"answer: {answer[:300]}")


if __name__ == "__main__":
    main()
