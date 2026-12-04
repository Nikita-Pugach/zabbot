"""Tools exposed to the LLM, implemented on top of the Zabbix query layer."""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

from ..zabbix import queries
from ..zabbix.client import ZabbixClient, ZabbixError

SEVERITY = {
    "0": "not classified",
    "1": "information",
    "2": "warning",
    "3": "average",
    "4": "high",
    "5": "disaster",
}

MAX_RESULT_CHARS = 8000


def _iso(ts: str | int) -> str:
    return datetime.fromtimestamp(int(ts)).isoformat(timespec="minutes")


def tool_definitions() -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": "search_hosts",
                "description": (
                    "Find monitored hosts in Zabbix by name substring and/or host group. "
                    "Use it to resolve a host mentioned by the user."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Part of the host name, e.g. 'web' or 'db-01'",
                        },
                        "group": {
                            "type": "string",
                            "description": "Host group name, e.g. 'Linux servers'",
                        },
                        "limit": {
                            "type": "integer",
                            "description": "Max hosts to return (default 50)",
                        },
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_problems",
                "description": "List currently open problems (alerts), optionally filtered.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "host": {"type": "string", "description": "Host name"},
                        "severity": {
                            "type": "integer",
                            "minimum": 1,
                            "maximum": 5,
                            "description": "Minimum severity: 1 info, 2 warning, 3 average, 4 high, 5 disaster",
                        },
                        "group": {
                            "type": "string",
                            "description": "Host group name, e.g. 'Linux servers'",
                        },
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "list_items",
                "description": (
                    "List available metrics (items) of a host. Use it to find the exact "
                    "metric name before requesting history."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "host": {"type": "string", "description": "Host name"},
                        "query": {
                            "type": "string",
                            "description": "Optional substring to filter metric names, e.g. 'cpu'",
                        },
                        "limit": {
                            "type": "integer",
                            "description": "Max items to return (default 50)",
                        },
                    },
                    "required": ["host"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_history",
                "description": (
                    "History of one metric over a period, downsampled to a few dozen points. "
                    "Returns points [[unixtime, value]] and min/max/avg/last. "
                    "Set compare=true to also get the previous period of the same length."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "host": {"type": "string", "description": "Host name"},
                        "item": {
                            "type": "string",
                            "description": "Metric name or key, e.g. 'CPU utilization'",
                        },
                        "hours": {
                            "type": "number",
                            "description": "How many hours back (default 1, max 168)",
                        },
                        "max_points": {
                            "type": "integer",
                            "description": "Number of points to return (default 30)",
                        },
                        "compare": {
                            "type": "boolean",
                            "description": "Also return the previous period and change percent",
                        },
                        "from": {
                            "type": "string",
                            "description": (
                                "Absolute start time, ISO 8601 like '2026-12-03T18:00'. "
                                "Use it instead of 'hours' for exact windows (e.g. yesterday evening)."
                            ),
                        },
                        "to": {
                            "type": "string",
                            "description": "Absolute end time, ISO 8601. Defaults to now.",
                        },
                    },
                    "required": ["host", "item"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_host_status",
                "description": (
                    "Composite snapshot of a host: availability, open problems and key "
                    "metrics (CPU, memory, disk, uptime) with last values."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {"host": {"type": "string", "description": "Host name"}},
                    "required": ["host"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_events",
                "description": (
                    "Recent events (problem triggers and recoveries) over a period. "
                    "Useful for 'what happened overnight' or 'were there reboots'."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "hours": {
                            "type": "number",
                            "description": "How many hours back (default 24, max 168)",
                        },
                        "host": {"type": "string", "description": "Optional host name"},
                        "from": {
                            "type": "string",
                            "description": "Absolute start time, ISO 8601 like '2026-12-03T18:00'",
                        },
                        "to": {
                            "type": "string",
                            "description": "Absolute end time, ISO 8601. Defaults to now.",
                        },
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_top_hosts",
                "description": (
                    "Rank hosts by the latest value of metrics matching a name, "
                    "e.g. 'CPU utilization'. Use for 'which host is the busiest'."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "metric": {
                            "type": "string",
                            "description": "Metric name substring, e.g. 'CPU utilization'",
                        },
                        "limit": {
                            "type": "integer",
                            "description": "How many hosts to return (default 5)",
                        },
                    },
                    "required": ["metric"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_maintenance",
                "description": (
                    "Maintenance windows: which hosts or groups are under maintenance, "
                    "when it started and ends."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "host": {"type": "string", "description": "Optional host name"}
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_problem_details",
                "description": (
                    "Details of one problem event by eventid: trigger expression, "
                    "affected hosts, tags, acknowledgements."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "eventid": {"type": "string", "description": "Event id from get_problems"}
                    },
                    "required": ["eventid"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_host_inventory",
                "description": (
                    "Inventory of a host: location, OS, vendor, serial number, notes."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {"host": {"type": "string", "description": "Host name"}},
                    "required": ["host"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_availability_summary",
                "description": (
                    "How many monitored hosts are available, unavailable or unknown. "
                    "Use for 'is everything alive' questions."
                ),
                "parameters": {"type": "object", "properties": {}},
            },
        },
    ]


def execute(name: str, raw_arguments: str, client: ZabbixClient) -> str:
    """Run a tool call and return a compact JSON string for the model."""
    try:
        args = json.loads(raw_arguments or "{}")
    except json.JSONDecodeError:
        return json.dumps({"error": f"invalid JSON arguments: {raw_arguments}"})

    try:
        result = _dispatch(name, args, client)
    except ZabbixError as exc:
        result = {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001 - the model should see the reason
        result = {"error": f"{type(exc).__name__}: {exc}"}

    text = json.dumps(result, ensure_ascii=False)
    if len(text) > MAX_RESULT_CHARS:
        # Never cut JSON in the middle: the model would receive broken data.
        text = json.dumps(
            {
                "truncated": True,
                "note": "Result is too large. Narrow the query or lower 'limit'.",
                "size": len(text),
            },
            ensure_ascii=False,
        )
    return text


def _dispatch(name: str, args: dict[str, Any], client: ZabbixClient) -> Any:
    if name == "search_hosts":
        limit = max(1, min(int(args.get("limit", 50)), 200))
        hosts = queries.find_hosts(
            client, args.get("query"), group=args.get("group"), limit=limit + 1
        )
        has_more = len(hosts) > limit
        return {
            "shown": min(len(hosts), limit),
            "has_more": has_more,
            "hosts": [
                {
                    "hostid": h["hostid"],
                    "host": h["host"],
                    "name": h.get("name"),
                    "status": "enabled" if h["status"] == "0" else "disabled",
                }
                for h in hosts[:limit]
            ],
        }

    if name == "get_problems":
        hostid = None
        if args.get("host"):
            hostid = _resolve_host(client, str(args["host"]))["hostid"]
        groupids = None
        if args.get("group"):
            groups = queries.find_groups(client, str(args["group"]))
            if not groups:
                return {"error": f"group '{args['group']}' not found"}
            groupids = [g["groupid"] for g in groups]
        problems = queries.get_problems(
            client,
            hostid=hostid,
            groupids=groupids,
            min_severity=args.get("severity"),
        )
        return [
            {
                "eventid": p["eventid"],
                "time": _iso(p["clock"]),
                "severity": SEVERITY.get(p["severity"], p["severity"]),
                "hosts": p.get("hosts", []),
                "problem": p["name"],
                "acknowledged": p.get("acknowledged") == "1",
            }
            for p in problems
        ]

    if name == "list_items":
        host = _resolve_host(client, str(args["host"]))
        limit = max(1, min(int(args.get("limit", 30)), 300))
        items = queries.find_items(client, host["hostid"], args.get("query"), limit=limit + 1)
        has_more = len(items) > limit
        return {
            "host": host["host"],
            "shown": min(len(items), limit),
            "has_more": has_more,
            "items": [
                {
                    "name": i["name"],
                    "key": i["key_"],
                    "units": i["units"],
                    "last_value": i.get("lastvalue"),
                }
                for i in items[:limit]
            ],
        }

    if name == "get_history":
        host = _resolve_host(client, str(args["host"]))
        item = _resolve_item(client, host["hostid"], str(args["item"]))
        hours = min(float(args.get("hours", 1)), 168.0)
        max_points = max(2, min(int(args.get("max_points", 30)), 500))
        series = queries.get_history(
            client,
            item,
            hours=hours,
            max_points=max_points,
            compare=bool(args.get("compare", False)),
            time_from=_parse_time(args.get("from")),
            time_till=_parse_time(args.get("to")),
        )
        payload: dict[str, Any] = {
            "host": host["host"],
            "item": series["name"],
            "units": series["units"],
            "from": _iso(series["from"]),
            "to": _iso(series["to"]),
            "raw_count": series["raw_count"],
            "source": series.get("source"),
            "stats": series.get("stats"),
            "points": series["points"],
        }
        if "previous" in series:
            payload["previous"] = {
                "from": _iso(series["previous"]["from"]),
                "to": _iso(series["previous"]["to"]),
                "stats": series["previous"].get("stats"),
            }
            payload["change_percent"] = series.get("change_percent")
        return payload

    if name == "get_host_status":
        host = _resolve_host(client, str(args["host"]))
        status = queries.get_host_status(client, host["hostid"])
        for problem in status["problems"]:
            problem["clock"] = _iso(problem["clock"])
        return status

    if name == "get_events":
        hostid = None
        if args.get("host"):
            hostid = _resolve_host(client, str(args["host"]))["hostid"]
        hours = min(float(args.get("hours", 24)), 168.0)
        events = queries.get_events(
            client,
            hours=hours,
            hostid=hostid,
            time_from=_parse_time(args.get("from")),
            time_till=_parse_time(args.get("to")),
        )
        return [
            {
                "time": _iso(e["clock"]),
                "event": e["name"],
                "severity": SEVERITY.get(e["severity"], e["severity"]),
                "resolved": e["value"] == "1",
            }
            for e in events
        ]

    if name == "get_top_hosts":
        limit = max(1, min(int(args.get("limit", 5)), 20))
        return queries.get_top_items(client, str(args["metric"]), limit=limit)

    if name == "get_maintenance":
        hostid = None
        if args.get("host"):
            hostid = _resolve_host(client, str(args["host"]))["hostid"]
        windows = queries.get_maintenance(client, hostid=hostid)
        return [
            {
                "name": w["name"],
                "type": "with data collection" if w["maintenance_type"] == "0" else "without data collection",
                "from": _iso(w["active_since"]),
                "to": _iso(w["active_till"]),
                "hosts": [h["host"] for h in w.get("hosts") or []],
                "groups": [g["name"] for g in w.get("groups") or []],
                "description": w.get("description") or None,
            }
            for w in windows
        ]

    if name == "get_problem_details":
        details = queries.get_problem_details(client, str(args["eventid"]))
        details["clock"] = _iso(details["clock"])
        details["severity"] = SEVERITY.get(details["severity"], details["severity"])
        return details

    if name == "get_host_inventory":
        host = _resolve_host(client, str(args["host"]))
        return queries.get_host_inventory(client, host["hostid"])

    if name == "get_availability_summary":
        return queries.get_availability_summary(client)

    raise ValueError(f"unknown tool: {name}")


def _parse_time(value: Any) -> int | None:
    """Accept unix timestamp or ISO 8601 (e.g. '2026-12-03T18:00')."""
    if value in (None, ""):
        return None
    text = str(value).strip()
    try:
        return int(float(text))
    except ValueError:
        pass
    try:
        return int(datetime.fromisoformat(text).timestamp())
    except ValueError as exc:
        raise ValueError(
            f"invalid time '{value}': expected ISO 8601 like '2026-12-03T18:00'"
        ) from exc


def _resolve_host(client: ZabbixClient, name: str) -> dict[str, Any]:
    hosts = queries.find_hosts(client, name)
    exact = [h for h in hosts if h["host"] == name or h.get("name") == name]
    if exact:
        return exact[0]
    if len(hosts) == 1:
        return hosts[0]
    if not hosts:
        raise ValueError(f"Хост «{name}» не найден в мониторинге.")
    raise ValueError(
        f"host '{name}' is ambiguous: " + ", ".join(h["host"] for h in hosts[:10])
    )


def _tokens(text: str) -> set[str]:
    return {w for w in re.split(r"[^a-zа-я0-9]+", text.lower()) if len(w) > 2}


# Model says "free memory", Zabbix calls it "Available memory in %".
SYNONYMS = {
    "free": {"available", "free"},
    "used": {"utilization", "used"},
    "usage": {"utilization", "used"},
    "traffic": {"bits", "net", "interface"},
    "ram": {"memory"},
    "processor": {"cpu"},
    "disk": {"fs", "space"},
}


def _expand(tokens: set[str]) -> set[str]:
    expanded = set(tokens)
    for token in tokens:
        expanded |= SYNONYMS.get(token, set())
    return expanded


# Words that make an item unlikely unless the user asked about them.
PENALTY_WORDS = {"swap", "inode", "guest", "steal", "softirq", "interrupt"}


def _score_item(query: str, item: dict[str, Any]) -> tuple[int, float]:
    """Literal word matches weigh more than synonym matches."""
    query_tokens = _tokens(query)
    item_tokens = _tokens(item["name"]) | _tokens(item["key_"])
    literal = len(query_tokens & item_tokens)
    expanded = len(_expand(query_tokens) & _expand(item_tokens))
    score = literal * 3 + expanded
    if query.lower() in item["name"].lower():
        score += 3
    if (item_tokens & PENALTY_WORDS) - query_tokens:
        score -= 3
    # Tie-break: prefer the shortest name (less unrelated words).
    closeness = literal / max(len(item_tokens), 1)
    return score, closeness


def _resolve_item(client: ZabbixClient, hostid: str, name: str) -> dict[str, Any]:
    items = queries.find_items(client, hostid, name)
    exact = [i for i in items if i["name"] == name or i["key_"] == name]
    if exact:
        return exact[0]
    if len(items) == 1:
        return items[0]

    # No match: pick the closest metric by name instead of giving up.
    available = queries.find_items(client, hostid, limit=500)
    best: dict[str, Any] | None = None
    best_key = (0, 0.0)
    for item in available:
        key = _score_item(name, item)
        if key > best_key:
            best, best_key = item, key

    if best is not None and best_key[0] >= 3:
        return best

    hint = [i["name"] for i in available[:15]]
    raise ValueError(
        f"Метрика «{name}» не найдена. Повтори запрос с одним из названий: "
        + ", ".join(hint)
    )
