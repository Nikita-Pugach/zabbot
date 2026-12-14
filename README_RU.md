# zabbot

Веб-чат с ИИ-агентом поверх Zabbix: спрашиваешь обычным языком - агент сам находит хост, достаёт метрики из Zabbix API и отвечает текстом или графиком.

[English version](./README.md)

![Python](https://img.shields.io/badge/Python-3.12-3776AB)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688)
![Docker](https://img.shields.io/badge/Docker-ready-2496ED)
![License](https://img.shields.io/badge/license-MIT-green)
[![tests](https://github.com/Nikita-Pugach/zabbot/actions/workflows/tests.yml/badge.svg)](https://github.com/Nikita-Pugach/zabbot/actions/workflows/tests.yml)
![uv](https://img.shields.io/badge/uv-managed-261230)

```text
пользователь -> веб-чат -> FastAPI -> агент (LLM + тулы) -> Zabbix API
```

## Скриншоты

**Чат**

![Чат](docs/screenshots/chat.png)

**График**

![График](docs/screenshots/chat-graph.png)

**Вход**

![Вход](docs/screenshots/login.png)

---

## Быстрый старт

### Вариант 1: всё в Docker (демо)

Поднимает Zabbix-стенд и приложение одной командой:

```bash
docker compose -f compose.demo.yaml up -d --build
```

Открыть <http://localhost:8000>. Первый запуск занимает 5-10 минут: скачиваются образы Zabbix и создаётся схема БД.

### Вариант 2: приложение к внешнему Zabbix

```bash
cp .env.example .env     # вписать ZABBIX_URL, ZABBIX_TOKEN, APP_PASSWORD, LLM_API_KEY
docker compose up -d --build
```

### Вариант 3: локальная разработка

```bash
uv sync
zabbot.cmd                # меню: статусы, запуск, логи, смена модели
```

или напрямую:

```bash
uv run uvicorn zabbot.api:app --port 8000
```

---

## Что умеет

- **Вопросы о состоянии** - «что сейчас сломано», «покажи состояние web-01».
- **История метрик** - «как менялся CPU за сутки», «память за неделю» с даунсэмплингом и трендами.
- **Графики** - строятся на клиенте по данным из Zabbix, до 20 хостов на одном графике.
- **Поиск по инфраструктуре** - хосты по группе, топ по метрике, события, обслуживание.
- **Честные отказы** - если данных нет, агент говорит об этом, а не выдумывает.
- **Остановка ответа** - кнопка «стоп» прерывает генерацию и не сохраняет прерванный ответ.
- **Статус стенда и модели** - две лампы в панели: отвечает ли Zabbix и доступен ли провайдер LLM.
- **Экспорт диалога** - переписка скачивается в Markdown.
- **История диалогов** - чаты сохраняются в SQLite, доступны в боковой панели, переименовываются и удаляются с подтверждением.

Агент работает только на чтение: отдельный Zabbix-пользователь, никаких изменений в мониторинге.

---

## Архитектура

```mermaid
flowchart LR
    U["Браузер<br/>HTML/JS + ECharts"] <-->|"HTTP + SSE"| API["FastAPI<br/>вход по cookie, /chat"]
    API <--> DB[("SQLite<br/>сессии, сообщения")]
    API --> AG["Агент<br/>промпт, лимит шагов, guard'ы"]
    AG <-->|"промпт и tool calls"| LLM["LLM<br/>OpenRouter или Ollama"]
    AG -->|"только через тулы"| Z["Zabbix API"]
```

- **LLM не ходит в Zabbix напрямую** - только через тулы, поэтому креды не попадают в промпт.
- **Модель не рисует графики** - она вызывает `get_history`, а спецификацию визуализации собирает код.
- **Провайдер модели меняется конфигом** - любой OpenAI-совместимый API (OpenRouter, Ollama, DashScope).

Как проходит один вопрос:

1. Браузер шлёт `POST /chat` с вопросом и последними сообщениями; FastAPI открывает или переиспользует чат в SQLite и отдаёт SSE-поток.
2. Агент отправляет модели системный промпт, историю и 11 описаний тулов.
3. Модель отвечает вызовами тулов; агент выполняет их через Zabbix API, повторные вызовы берёт из memo и шлёт события `tool` и `chart`.
4. Когда модель вернула текст, guard'ы сверяют его с результатами тулов; ответ сохраняется и уходит событием `answer`, затем `done`.
5. Стоп прерывает поток и выставляет событие отмены; прерванный ответ не сохраняется.

Поток событий SSE:

```text
{"type": "tool",   "name": "get_history", "arguments": "{...}"}
{"type": "chart",  "spec": {"title": "...", "series": [...]}}
{"type": "answer", "text": "..."}
{"type": "done"}
```

---

## Тулы агента

| Тул | Назначение |
|---|---|
| `search_hosts` | найти хосты по имени или группе |
| `get_host_status` | доступность, проблемы и ключевые метрики одним вызовом |
| `get_problems` | открытые проблемы, с фильтрами по хосту, группе и важности |
| `list_items` | доступные метрики хоста |
| `get_history` | история метрики; тренды для длинных периодов, `compare` для сравнения |
| `get_top_hosts` | рейтинг хостов по последнему значению метрики |
| `get_events` | срабатывания и восстановления за период |
| `get_maintenance` | окна обслуживания |
| `get_problem_details` | выражение триггера, теги, подтверждения |
| `get_host_inventory` | инвентарь хоста |
| `get_availability_summary` | сколько хостов доступно, недоступно, неизвестно |

---

## Конфигурация

Все настройки - в `.env` (см. `.env.example`).

| Переменная | Назначение |
|---|---|
| `APP_USER` / `APP_PASSWORD` | логин и пароль для входа в веб-интерфейс |
| `APP_SECRET` | секрет для подписи сессионной cookie |
| `ZABBIX_URL` | адрес Zabbix, например `http://localhost:8080` |
| `ZABBIX_TOKEN` | API-токен (Zabbix 6.4+) |
| `ZABBIX_USER` / `ZABBIX_PASSWORD` | альтернатива токену для старых версий |
| `LLM_BASE_URL` | OpenAI-совместимый эндпоинт |
| `LLM_MODEL` | имя модели |
| `LLM_API_KEY` | ключ провайдера |

Примеры:

```ini
# OpenRouter (бесплатные модели)
LLM_BASE_URL=https://openrouter.ai/api/v1
LLM_MODEL=nvidia/nemotron-3-ultra-550b-a55b:free

# Ollama (локально, без интернета)
LLM_BASE_URL=http://localhost:11434/v1
LLM_MODEL=qwen2.5:3b
```

---

## Структура

```text
src/zabbot/
├─ api.py            FastAPI + SSE
├─ config.py         настройки из .env
├─ agent/            цикл агента и описания тулов
├─ llm/client.py     клиент OpenAI-совместимых API
└─ zabbix/           JSON-RPC клиент и слой запросов

web/index.html       чат (ванильный JS, ECharts, marked)
dev/zabbix/          локальный стенд Zabbix в Docker
scripts/             меню, smoke-тесты, оценка моделей
docs/                vision, журнал решений
```

---

## Скрипты

| Скрипт | Что делает |
|---|---|
| `scripts/menu.py` | интерактивное меню (через `zabbot.cmd`) |
| `scripts/smoke.py` | проверка подключения к Zabbix |
| `scripts/tools_check.py` | прогон всех тулов без модели |
| `scripts/model_eval.py` | сравнение локальных моделей |
| `scripts/run_vision_check.py` | прогон эталонных вопросов из `docs/vision.md` |

---

## Тесты

```bash
uv run pytest -q
```

Юнит-тесты работают без Docker и без сети: Zabbix-клиент подменяется заглушкой. Покрыты резолв хостов и метрик (включая кириллицу и синонимы), даунсэмплинг и тренды, защита от выдуманных значений и сборка графиков.

---

## Статус

Работает: агент и 11 инструментов, веб-чат, история диалогов, графики, вход по логину, Docker-демо, меню.

Основной провайдер - OpenRouter (`nvidia/nemotron-3-ultra-550b-a55b:free`), локальная `qwen2.5:3b` остаётся офлайн-фолбэком. На 12 эталонных вопросах из [`docs/vision.md`](docs/vision.md) облачная модель отвечает верно на все 12, локальная - на 9 из 12. Таблица по вопросам - в [`docs/eval.md`](docs/eval.md).

Дальше: масштабный тест на 50-100 хостах.

---

## Ограничения

- Работает только на чтение - изменять Zabbix через чат нельзя.
- Логи приложений в Zabbix не хранятся, о них агент честно скажет.
- Веб-интерфейс защищён входом по логину и паролю (`APP_USER`, `APP_PASSWORD` в `.env`). Без пароля приложение не запускается.

---

## Документация

- [`docs/vision.md`](docs/vision.md) - что делаем, для кого, эталонные вопросы.
- [`docs/decisions.md`](docs/decisions.md) - журнал решений и обоснования.
- [`docs/eval.md`](docs/eval.md) - оценка на эталонных вопросах.

---

## Лицензия

MIT - см. [LICENSE](LICENSE).
