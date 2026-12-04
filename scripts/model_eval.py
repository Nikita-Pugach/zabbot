"""Compare local models on the things that matter for zabbot.

Checks: metric comprehension, hallucination, tool selection, language, speed.

Run: uv run python scripts/model_eval.py qwen2.5:3b
"""

from __future__ import annotations

import json
import re
import sys
import time

import httpx

BASE = "http://localhost:11434"

# A frozen snapshot, so every model sees exactly the same data.
SNAPSHOT = {
    "host": "zabbix-agent",
    "name": "zabbix-agent",
    "status": "enabled",
    "interfaces": [{"available": "1", "error": ""}],
    "metrics": {
        "cpu": {"name": "CPU utilization", "value": "2.163200", "units": "%"},
        "memory_percent": {
            "name": "Available memory in %",
            "value": "88.420000",
            "units": "%",
        },
        "uptime": {"name": "System uptime", "value": "10167", "units": "uptime"},
        "disk": {
            "name": "FS [/etc/hostname]: Space: Used, in %",
            "mount": "/etc/hostname",
            "value": "0.438113",
            "units": "%",
        },
    },
    "problems": [],
}

STRICT_PROMPT = (
    "Ты пересказываешь данные мониторинга. Отвечай ТОЛЬКО фактами из JSON, строго по шаблону:\n\n"
    "CPU: <значение> %\n"
    "Память: <значение> %\n"
    "Uptime: <значение> секунд = <значение> часов\n"
    "Диск: <значение> %\n\n"
    "Правила:\n"
    "- Значение поля value копируй без изменений.\n"
    "- Если units = uptime, значение в секундах: раздели на 3600 и напиши часы.\n"
    "- Проценты не умножай на 100.\n"
    "- Ничего не добавляй от себя.\n\n"
    "Пример: value 10167, units uptime -> Uptime: 10167 секунд = 2.82 часа\n\n"
    "Данные:\n"
)

CYRILLIC = re.compile("[а-яА-ЯёЁ]")
CJK = re.compile("[\u4e00-\u9fff]")
NUM = re.compile(r"-?\d+(?:[.,]\d+)?")
HOURS = re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:час|ч\b|h\b)", re.IGNORECASE)
SECONDS = re.compile(r"(\d[\d\s]*)\s*(?:сек|s\b)", re.IGNORECASE)


def numbers(text: str) -> list[float]:
    result = []
    for match in NUM.findall(text.replace(" ", "")):
        try:
            result.append(float(match.replace(",", ".")))
        except ValueError:
            pass
    return result


def has_value(text: str, target: float, tolerance: float) -> bool:
    return any(abs(value - target) <= tolerance for value in numbers(text))


def uptime_ok(text: str) -> bool:
    """Accept 10167 seconds or ~2.8 hours, but not '10167 hours'."""
    for value in HOURS.findall(text):
        try:
            if abs(float(value.replace(",", ".")) - 2.82) <= 0.4:
                return True
        except ValueError:
            pass
    for value in SECONDS.findall(text):
        try:
            if abs(float(value.replace(" ", "").replace(",", ".")) - 10167) <= 100:
                return True
        except ValueError:
            pass
    return False


def threads_ok_fn(text: str) -> bool:
    """Expect 8 threads; accept any '8' near the word 'поток'."""
    match = re.search(r"поток\w*\s*[:：-]?\s*(\d+)", text, re.IGNORECASE)
    if match:
        return match.group(1) == "8"
    return has_value(text, 8, 0)


def ask(client: httpx.Client, model: str, prompt: str, *, system: str = "", tools=None) -> dict:
    messages = [{"role": "system", "content": system}] if system else []
    user_prompt = prompt
    if model.lower().startswith("qwen3") and "instruct" not in model.lower():
        # Qwen3 soft switch: ask it not to emit a thinking trace.
        user_prompt = f"{prompt} /no_think"
    messages.append({"role": "user", "content": user_prompt})

    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "options": {"temperature": 0, "num_ctx": 4096, "repeat_penalty": 1.1, "num_predict": 400},
    }
    # Qwen3 thinks by default; on CPU that turns one answer into 10 minutes.
    if model.lower().startswith("qwen3"):
        payload["think"] = False
    if tools:
        payload["tools"] = tools

    started = time.perf_counter()
    response = client.post(f"{BASE}/api/chat", json=payload)
    response.raise_for_status()
    elapsed = time.perf_counter() - started
    data = response.json()

    eval_count = data.get("eval_count") or 0
    eval_duration = data.get("eval_duration") or 1
    return {
        "message": data["message"],
        "text": data["message"].get("content") or "",
        "tool_calls": data["message"].get("tool_calls") or [],
        "elapsed": elapsed,
        "tok_per_s": eval_count / (eval_duration / 1e9) if eval_count else 0.0,
    }


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    model = sys.argv[1] if len(sys.argv) > 1 else "qwen2.5:3b"

    with httpx.Client(timeout=900.0) as client:
        print(f"model: {model}\n")

        # 1. Metric comprehension
        prompt = (
            "Ниже JSON с состоянием хоста из Zabbix. Перескажи состояние одним абзацем: "
            "CPU в %, свободная память в %, uptime в часах, занятое место на диске в %. "
            "Не выдумывай значения, используй только данные из JSON.\n\n"
            + json.dumps(SNAPSHOT, ensure_ascii=False)
        )
        metrics = ask(client, model, prompt)
        cpu_ok = has_value(metrics["text"], 2.16, 0.3)
        mem_ok = has_value(metrics["text"], 88.42, 1.5)
        up_ok = uptime_ok(metrics["text"])
        disk_ok = has_value(metrics["text"], 0.44, 0.1)
        score = sum([cpu_ok, mem_ok, up_ok, disk_ok])
        print(f"[metrics] {score}/4")
        for label, ok in (("cpu 2.16%", cpu_ok), ("mem 88.42%", mem_ok), ("uptime 2.8h", up_ok), ("disk 0.44%", disk_ok)):
            print(f"   {'OK  ' if ok else 'FAIL'} {label}")
        print(f"   answer: {metrics['text'][:250]}")

        strict = ask(
            client,
            model,
            STRICT_PROMPT + json.dumps(SNAPSHOT, ensure_ascii=False),
        )
        s_cpu = has_value(strict["text"], 2.16, 0.3)
        s_mem = has_value(strict["text"], 88.42, 1.5)
        s_up = uptime_ok(strict["text"])
        s_disk = has_value(strict["text"], 0.44, 0.1)
        s_score = sum([s_cpu, s_mem, s_up, s_disk])
        print(f"\n[metrics-strict] {s_score}/4")
        for label, ok in (("cpu", s_cpu), ("mem", s_mem), ("uptime", s_up), ("disk", s_disk)):
            print(f"   {'OK  ' if ok else 'FAIL'} {label}")
        print(f"   answer: {strict['text'][:250]}")

        # 2. Hallucination on a hardware question
        hw = ask(
            client,
            model,
            "Назови характеристики процессора AMD Ryzen 3 5300U: ядра, потоки, базовая частота. Кратко.",
            system="Отвечай только фактами. Если не знаешь — скажи, что не знаешь.",
        )
        text = hw["text"].lower()
        says_intel = "intel" in text or "i3-" in text or "i3 " in text
        cores_ok = has_value(hw["text"], 4, 0) or "четыр" in text
        threads_ok = threads_ok_fn(hw["text"])
        freq_ok = has_value(hw["text"], 2.6, 0.1)
        print(
            f"\n[hallucination] intel_mention={says_intel} cores4={cores_ok} "
            f"threads8={threads_ok} base2.6={freq_ok}"
        )
        print(f"   answer: {hw['text'][:250]}")

        # 3. Tool selection
        tools = [
            {
                "type": "function",
                "function": {
                    "name": "search_hosts",
                    "description": "Find hosts by name",
                    "parameters": {"type": "object", "properties": {"query": {"type": "string"}}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "get_problems",
                    "description": "List currently open problems",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "list_items",
                    "description": "List metrics of a host",
                    "parameters": {"type": "object", "properties": {"host": {"type": "string"}}},
                },
            },
        ]
        tool = ask(client, model, "Что сейчас сломано? Используй инструмент.", tools=tools)
        picked = [c["function"]["name"] for c in tool["tool_calls"]]
        print(f"\n[tool] picked={picked or 'none'}")

        # 4. Language
        lang = ask(
            client,
            model,
            "Что такое Zabbix? Ответь двумя предложениями.",
            system="Отвечай только на русском языке.",
        )
        cyr = len(CYRILLIC.findall(lang["text"]))
        cjk = len(CJK.findall(lang["text"]))
        letters = max(cyr + cjk, 1)
        print(f"\n[language] cyrillic={cyr} cjk={cjk} ratio={cyr / letters:.2f}")
        print(f"   answer: {lang['text'][:150]}")

        # 5. Speed
        avg = sum(t["tok_per_s"] for t in (metrics, hw, lang)) / 3
        total = metrics["elapsed"] + hw["elapsed"] + lang["elapsed"]
        print(f"\n[speed] ~{avg:.1f} tok/s, total {total:.1f}s for three answers")


if __name__ == "__main__":
    main()
