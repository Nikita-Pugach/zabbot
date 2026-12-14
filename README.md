# zabbot

A web chat with an AI agent on top of Zabbix: ask in plain language - the agent finds the host, pulls metrics from the Zabbix API and answers with text or a chart.

[Русская версия](./README_RU.md)

![Python](https://img.shields.io/badge/Python-3.12-3776AB)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688)
![Docker](https://img.shields.io/badge/Docker-ready-2496ED)
![License](https://img.shields.io/badge/license-MIT-green)
[![tests](https://github.com/Nikita-Pugach/zabbot/actions/workflows/tests.yml/badge.svg)](https://github.com/Nikita-Pugach/zabbot/actions/workflows/tests.yml)
![uv](https://img.shields.io/badge/uv-managed-261230)

```text
user -> web chat -> FastAPI -> agent (LLM + tools) -> Zabbix API
```

## Screenshots

**Chat**

![Chat](docs/screenshots/chat.png)

**Chart**

![Chart](docs/screenshots/chat-graph.png)

**Login**

![Login](docs/screenshots/login.png)

---

## Quick start

### Option 1: everything in Docker (demo)

Brings up the Zabbix stand and the app with one command:

```bash
docker compose -f compose.demo.yaml up -d --build
```

Open <http://localhost:8000>. The first run takes 5-10 minutes: images are downloaded and the database schema is created.

### Option 2: the app against an external Zabbix

```bash
cp .env.example .env     # fill in ZABBIX_URL, ZABBIX_TOKEN, APP_PASSWORD, LLM_API_KEY
docker compose up -d --build
```

### Option 3: local development

```bash
uv sync
zabbot.cmd                # menu: status, start, logs, model switch
```

or directly:

```bash
uv run uvicorn zabbot.api:app --port 8000
```

---

## What it does

- **Status questions** - "what is broken right now", "show the state of web-01".
- **Metric history** - "how did CPU change over the day", "memory over a week" with downsampling and trends.
- **Charts** - built client-side from Zabbix data, up to 20 hosts per chart.
- **Infrastructure search** - hosts by group, top by metric, events, maintenance.
- **Honest refusals** - if there is no data, the agent says so instead of making it up.
- **Stop a reply** - the stop button aborts generation and does not save the interrupted answer.
- **Stand and model status** - two lights in the sidebar: is Zabbix up and is the LLM provider reachable.
- **Chat export** - the conversation downloads as Markdown.
- **Chat history** - chats are stored in SQLite, listed in the sidebar, renamed and deleted with confirmation.

The agent is read-only: a dedicated Zabbix user, no changes to monitoring.

---

## Architecture

```mermaid
flowchart LR
    U["Browser<br/>HTML/JS + ECharts"] <-->|"HTTP + SSE"| API["FastAPI<br/>cookie login, /chat"]
    API <--> DB[("SQLite<br/>sessions, messages")]
    API --> AG["Agent<br/>prompt, step limit, guards"]
    AG <-->|"prompt and tool calls"| LLM["LLM<br/>OpenRouter or Ollama"]
    AG -->|"tools only"| Z["Zabbix API"]
```

- **The LLM never talks to Zabbix directly** - only through tools, so credentials never enter the prompt.
- **The model does not draw charts** - it calls `get_history`, and the code builds the chart spec.
- **The provider is a config switch** - any OpenAI-compatible API (OpenRouter, Ollama, DashScope).

How one question flows:

1. The browser sends `POST /chat` with the question and recent history; FastAPI opens or reuses a chat in SQLite and starts an SSE stream.
2. The agent sends the system prompt, history and 11 tool definitions to the LLM.
3. The LLM answers with tool calls; the agent runs them against Zabbix API, reuses repeated calls from a per-question memo, and emits `tool` and `chart` events.
4. When the LLM returns text, guards check it against the tool results; the answer is saved and sent as an `answer` event, then `done`.
5. Stop aborts the stream and sets a cancel event; the interrupted answer is not saved.

SSE events:

```text
{"type": "tool",   "name": "get_history", "arguments": "{...}"}
{"type": "chart",  "spec": {"title": "...", "series": [...]}}
{"type": "answer", "text": "..."}
{"type": "done"}
```

---

## Agent tools

| Tool | Purpose |
|---|---|
| `search_hosts` | find hosts by name or group |
| `get_host_status` | availability, problems and key metrics in one call |
| `get_problems` | open problems, filtered by host, group and severity |
| `list_items` | available metrics of a host |
| `get_history` | metric history; trends for long ranges, `compare` for period over period |
| `get_top_hosts` | hosts ranked by the latest metric value |
| `get_events` | triggers and recoveries over a period |
| `get_maintenance` | maintenance windows |
| `get_problem_details` | trigger expression, tags, acknowledgements |
| `get_host_inventory` | host inventory |
| `get_availability_summary` | how many hosts are available, unavailable, unknown |

---

## Configuration

All settings live in `.env` (see `.env.example`).

| Variable | Purpose |
|---|---|
| `APP_USER` / `APP_PASSWORD` | login and password for the web UI |
| `APP_SECRET` | signing secret for the session cookie |
| `ZABBIX_URL` | Zabbix address, e.g. `http://localhost:8080` |
| `ZABBIX_TOKEN` | API token (Zabbix 6.4+) |
| `ZABBIX_USER` / `ZABBIX_PASSWORD` | alternative to the token for older versions |
| `LLM_BASE_URL` | OpenAI-compatible endpoint |
| `LLM_MODEL` | model name |
| `LLM_API_KEY` | provider key |

Examples:

```ini
# OpenRouter (free models)
LLM_BASE_URL=https://openrouter.ai/api/v1
LLM_MODEL=nvidia/nemotron-3-ultra-550b-a55b:free

# Ollama (local, no internet)
LLM_BASE_URL=http://localhost:11434/v1
LLM_MODEL=qwen2.5:3b
```

---

## Layout

```text
src/zabbot/
├─ api.py            FastAPI + SSE
├─ config.py         settings from .env
├─ agent/            agent loop and tool definitions
├─ llm/client.py     OpenAI-compatible client
└─ zabbix/           JSON-RPC client and query layer

web/index.html       chat (vanilla JS, ECharts, marked)
dev/zabbix/          local Zabbix stand in Docker
scripts/             menu, smoke tests, model evaluation
docs/                vision, decision log
```

---

## Scripts

| Script | What it does |
|---|---|
| `scripts/menu.py` | interactive menu (via `zabbot.cmd`) |
| `scripts/smoke.py` | Zabbix connection check |
| `scripts/tools_check.py` | run every tool without the model |
| `scripts/model_eval.py` | compare local models |
| `scripts/run_vision_check.py` | run the reference questions from `docs/vision.md` |

---

## Tests

```bash
uv run pytest -q
```

Unit tests run without Docker and without network: the Zabbix client is replaced with a stub. Covered: host and metric resolution (including Cyrillic and synonyms), downsampling and trends, guards against invented values, chart assembly.

---

## Status

Working: the agent and 11 tools, web chat, chat history, charts, login, Docker demo, menu.

The primary provider is OpenRouter (`nvidia/nemotron-3-ultra-550b-a55b:free`), with local `qwen2.5:3b` as an offline fallback. On the 12 reference questions from [`docs/vision.md`](docs/vision.md) the cloud model answers 12 of 12 correctly, the local one 9 of 12. The question-by-question table is in [`docs/eval.md`](docs/eval.md).

Next: a scale test on 50-100 hosts.

---

## Limitations

- Read-only - nothing in Zabbix can be changed from the chat.
- Application logs are not stored in Zabbix; the agent says so honestly.
- The web UI is protected by a login and password (`APP_USER`, `APP_PASSWORD` in `.env`). Without a password the app does not serve pages.

---

## Documentation

- [`docs/vision.md`](docs/vision.md) - what we build, for whom, reference questions.
- [`docs/decisions.md`](docs/decisions.md) - decision log and rationale.
- [`docs/eval.md`](docs/eval.md) - evaluation on the reference questions (in Russian).

---

## License

MIT - see [LICENSE](LICENSE).
