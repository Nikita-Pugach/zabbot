"""High-level read-only queries on top of the raw Zabbix client.

These functions return plain dicts/lists that are easy to serialise
and to hand over to an LLM.
"""

from __future__ import annotations

import time
from typing import Any

from .client import ZabbixClient

# Zabbix item value_type -> history type used in history.get
NUMERIC_TYPES = (0, 3)  # float, unsigned
HISTORY_TYPE = {0: 0, 1: 1, 2: 2, 3: 3, 4: 4}

SEVERITY_LABELS = {
    0: "не классифицировано",
    1: "Информация",
    2: "Предупреждение",
    3: "Средняя",
    4: "Высокая",
    5: "Чрезвычайная",
}

MAX_RAW_ROWS = 50_000

# Key metrics shown in the composite host status.
KEY_METRICS = {
    "cpu": "system.cpu.util",
    "memory_percent": "vm.memory.size[pavailable]",
    "disk_used_percent": "vfs.fs.size[/,pused]",
    "uptime": "system.uptime",
}


def find_groups(client: ZabbixClient, query: str, *, limit: int = 20) -> list[dict[str, Any]]:
    return client.call(
        "hostgroup.get",
        {"output": ["groupid", "name"], "search": {"name": query}, "limit": limit},
    )


def find_hosts(
    client: ZabbixClient,
    query: str | None = None,
    *,
    group: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Find hosts by name substring and/or host group name."""
    params: dict[str, Any] = {
        "output": ["hostid", "host", "name", "status"],
        "limit": limit,
    }
    if query:
        params["search"] = {"host": query, "name": query}
        params["searchByAny"] = True
    if group:
        groups = find_groups(client, group)
        if not groups:
            return []
        params["groupids"] = [g["groupid"] for g in groups]
    return client.call("host.get", params)


def find_items(
    client: ZabbixClient,
    hostid: str,
    query: str | None = None,
    *,
    limit: int = 500,
) -> list[dict[str, Any]]:
    params: dict[str, Any] = {
        "output": ["itemid", "name", "key_", "value_type", "units", "lastvalue", "lastclock"],
        "hostids": [hostid],
        "sortfield": "name",
        "limit": limit,
    }
    if query:
        params["search"] = {"name": query, "key_": query}
        params["searchByAny"] = True
    return client.call("item.get", params)


def get_problems(
    client: ZabbixClient,
    *,
    hostid: str | None = None,
    groupids: list[str] | None = None,
    min_severity: int | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Currently open problems, optionally filtered by host, group and severity."""
    params: dict[str, Any] = {
        "output": ["eventid", "name", "severity", "clock", "acknowledged", "objectid"],
        "recent": True,
        "sortfield": ["eventid"],
        "sortorder": "DESC",
        "limit": limit,
    }
    if hostid:
        params["hostids"] = [hostid]
    if groupids:
        params["groupids"] = groupids
    if min_severity is not None:
        params["severities"] = list(range(int(min_severity), 6))

    problems = client.call("problem.get", params)
    problems = _attach_hosts(client, problems)
    for problem in problems:
        problem["severity_label"] = SEVERITY_LABELS.get(
            int(problem.get("severity") or 0), "неизвестно"
        )
        problem["acknowledged_label"] = (
            "подтверждена"
            if str(problem.get("acknowledged")) == "1"
            else "не подтверждена"
        )
        clock = int(problem.get("clock") or 0)
        if clock:
            problem["clock_label"] = time.strftime("%d.%m %H:%M", time.localtime(clock))
    return problems


def _attach_hosts(client: ZabbixClient, problems: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not problems:
        return problems
    triggerids = list({p["objectid"] for p in problems})
    triggers = client.call(
        "trigger.get",
        {"triggerids": triggerids, "output": ["triggerid"], "selectHosts": ["host", "name"]},
    )
    by_trigger = {t["triggerid"]: [h["host"] for h in t.get("hosts") or []] for t in triggers}
    for problem in problems:
        problem["hosts"] = by_trigger.get(problem["objectid"], [])
    return problems


def get_events(
    client: ZabbixClient,
    *,
    hours: float = 24.0,
    hostid: str | None = None,
    limit: int = 50,
    time_from: int | None = None,
    time_till: int | None = None,
) -> list[dict[str, Any]]:
    """Recent events (problem/recovery), newest first."""
    now = int(time_till) if time_till is not None else int(time.time())
    start = int(time_from) if time_from is not None else int(now - hours * 3600)
    if start >= now:
        raise ValueError("'from' must be earlier than 'to'")

    params: dict[str, Any] = {
        "output": ["eventid", "clock", "name", "severity", "value"],
        "time_from": start,
        "time_till": now,
        "sortfield": ["clock"],
        "sortorder": "DESC",
        "limit": limit,
    }
    if hostid:
        params["hostids"] = [hostid]
    return client.call("event.get", params)


def get_top_items(
    client: ZabbixClient,
    query: str,
    *,
    limit: int = 10,
    max_items: int = 1000,
) -> list[dict[str, Any]]:
    """Top hosts by the latest value of items matching ``query``."""
    # item.get also returns template items, so restrict to real hosts.
    hostids = [
        h["hostid"]
        for h in client.call(
            "host.get", {"output": ["hostid"], "filter": {"status": "0"}}
        )
    ]
    items = client.call(
        "item.get",
        {
            "output": [
                "itemid",
                "name",
                "key_",
                "units",
                "lastvalue",
                "lastclock",
                "hostid",
                "value_type",
            ],
            "search": {"name": query},
            "hostids": hostids,
            "limit": max_items,
        },
    )

    ranked: list[tuple[float, dict[str, Any]]] = []
    for item in items:
        if int(item.get("value_type", 0)) not in NUMERIC_TYPES:
            continue
        clock = int(item.get("lastclock") or 0)
        if not clock:
            continue
        try:
            value = float(item["lastvalue"])
        except (KeyError, TypeError, ValueError):
            continue
        ranked.append((value, item))

    ranked.sort(key=lambda pair: pair[0], reverse=True)
    ranked = ranked[:limit]
    if not ranked:
        return []

    hostids = list({item["hostid"] for _, item in ranked})
    hosts = client.call("host.get", {"hostids": hostids, "output": ["hostid", "host"]})
    names = {h["hostid"]: h["host"] for h in hosts}

    return [
        {
            "host": names.get(item["hostid"], item["hostid"]),
            "name": item["name"],
            "key": item["key_"],
            "units": item["units"],
            "last_value": round(value, 4),
            "updated": time.strftime(
                "%d.%m %H:%M", time.localtime(int(item["lastclock"]))
            ),
        }
        for value, item in ranked
    ]


def get_host_status(client: ZabbixClient, hostid: str) -> dict[str, Any]:
    """Composite snapshot: availability, open problems and key metrics."""
    hosts = client.call(
        "host.get",
        {
            "hostids": [hostid],
            "output": ["hostid", "host", "name", "status"],
            "selectInterfaces": ["available", "error"],
        },
    )
    if not hosts:
        raise ValueError(f"host {hostid} not found")
    host = hosts[0]
    disabled = host["status"] != "0"

    metrics: dict[str, Any] = {}
    labels = {
        "cpu": "Загрузка CPU",
        "memory_percent": "Свободная память",
        "uptime": "Время работы",
        "disk": "Занято на диске",
    }
    if not disabled:
        items = find_items(client, hostid)
        for label, key in KEY_METRICS.items():
            match = next((i for i in items if i["key_"] == key), None)
            if not match:
                continue
            clock = int(match.get("lastclock") or 0)
            if not clock:
                continue
            raw = match.get("lastvalue") or None
            entry: dict[str, Any] = {
                "label": labels.get(label, match["name"]),
                "name": match["name"],
                "value": raw,
                "units": match["units"],
                "clock": clock,
                "updated": time.strftime("%d.%m %H:%M", time.localtime(clock)),
            }
            # Small models confuse units, so give them ready-to-use strings.
            try:
                number = float(raw)  # type: ignore[arg-type]
            except (TypeError, ValueError):
                number = None
            if number is not None:
                entry["value"] = round(number, 2)
                entry["display"] = f"{round(number, 2)} {match['units']}".strip()
                if label == "uptime":
                    entry["display"] = _format_uptime(number)
            metrics[label] = entry

        # Filesystem items are discovered per mount, so pick "/" when present.
        disk = _pick_disk_item(items)
        if disk:
            mount, item = disk
            clock = int(item.get("lastclock") or 0)
            if clock:
                raw_disk = item.get("lastvalue") or None
                disk_entry: dict[str, Any] = {
                    "label": labels["disk"],
                    "name": item["name"],
                    "mount": mount,
                    "value": raw_disk,
                    "units": item["units"],
                    "clock": clock,
                    "updated": time.strftime("%d.%m %H:%M", time.localtime(clock)),
                }
                try:
                    disk_number = float(raw_disk)  # type: ignore[arg-type]
                    disk_entry["value"] = round(disk_number, 2)
                    disk_entry["display"] = f"{round(disk_number, 2)} %"
                except (TypeError, ValueError):
                    pass
                metrics["disk"] = disk_entry

    interfaces = [
        {"available": i.get("available"), "error": i.get("error")}
        for i in host.get("interfaces") or []
    ]

    result: dict[str, Any] = {
        "host": host["host"],
        "name": host.get("name"),
        "status": "enabled" if host["status"] == "0" else "disabled",
        "interfaces": interfaces,
        "metrics": metrics,
        "problems": get_problems(client, hostid=hostid, limit=20),
    }
    if disabled:
        result["note"] = "Хост отключён в мониторинге: метрики недоступны."
    return result


PSEUDO_MOUNTS = ("/etc/", "/dev/", "/proc/", "/sys/", "/run/")


def _pick_disk_item(items: list[dict[str, Any]]) -> tuple[str, dict[str, Any]] | None:
    """Pick the most relevant 'space used, %' item, preferring the root mount."""
    best: tuple[str, dict[str, Any]] | None = None
    for item in items:
        key = item["key_"]
        if not key.endswith(",pused]"):
            continue
        if not (key.startswith("vfs.fs.size[") or key.startswith("vfs.fs.dependent.size[")):
            continue
        mount = key[key.find("[") + 1 : key.rfind(",")]
        if mount == "/":
            return (mount, item)
        if mount.startswith(PSEUDO_MOUNTS):
            continue
        if best is None:
            best = (mount, item)
    return best


def _format_uptime(seconds: float) -> str:
    """Human-readable uptime without bogus fractions like '0.0 h'."""
    total = int(seconds)
    if total < 60:
        return f"{total} с"
    minutes, sec = divmod(total, 60)
    if minutes < 60:
        return f"{minutes} мин" + (f" {sec} с" if sec else "")
    hours, minutes = divmod(minutes, 60)
    if hours < 24:
        return f"{hours} ч" + (f" {minutes} мин" if minutes else "")
    days, hours = divmod(hours, 24)
    return f"{days} дн" + (f" {hours} ч" if hours else "")


def get_history(
    client: ZabbixClient,
    item: dict[str, Any],
    *,
    hours: float = 1.0,
    max_points: int = 60,
    mode: str = "avg",
    compare: bool = False,
    time_from: int | None = None,
    time_till: int | None = None,
) -> dict[str, Any]:
    """Return history of an item, downsampled to at most ``max_points``.

    The window is either absolute (``time_from``/``time_till``, unix seconds)
    or relative to now (``hours``). With ``compare=True`` the previous period
    of the same length is fetched too, so the caller can compute a delta.
    """
    now = int(time_till) if time_till is not None else int(time.time())
    start = int(time_from) if time_from is not None else int(now - hours * 3600)
    if start >= now:
        raise ValueError("'from' must be earlier than 'to'")

    span = now - start
    fetch_from = start - span if compare else start
    value_type = int(item.get("value_type", 0))

    # History keeps raw values for ~7 days, trends keep hourly aggregates
    # for ~365 days. Long ranges must use trends, otherwise we silently
    # return "no data" while the data exists.
    use_trends = value_type in NUMERIC_TYPES and span > 72 * 3600
    if use_trends:
        rows = _fetch_trends(client, item["itemid"], fetch_from, now)
        source = "trends (hourly aggregates)"
    else:
        rows = client.call(
            "history.get",
            {
                "output": ["clock", "value"],
                "history": HISTORY_TYPE.get(value_type, 0),
                "itemids": [item["itemid"]],
                "time_from": fetch_from,
                "time_till": now,
                "sortfield": "clock",
                "sortorder": "ASC",
                "limit": MAX_RAW_ROWS,
            },
        )
        source = "history (raw values)"

    result: dict[str, Any] = {
        "itemid": item["itemid"],
        "name": item.get("name"),
        "units": item.get("units", ""),
        "from": start,
        "to": now,
        "source": source,
        "raw_count": len(rows),
        "points": [],
    }

    if not rows:
        return result

    # Text-like values are not numeric: return the last few as-is.
    if value_type not in NUMERIC_TYPES:
        result["points"] = [[int(r["clock"]), r["value"]] for r in rows[-max_points:]]
        return result

    current = [r for r in rows if int(r["clock"]) >= start] if compare else rows
    result["points"], result["stats"] = _downsample(current, start, now, max_points, mode)

    if compare:
        previous = [r for r in rows if int(r["clock"]) < start]
        points, stats = _downsample(previous, fetch_from, start, max_points, mode)
        result["previous"] = {"from": fetch_from, "to": start, "points": points, "stats": stats}

        cur_avg = result["stats"].get("avg") if result["stats"] else None
        prev_avg = stats.get("avg") if stats else None
        if cur_avg is not None and prev_avg:
            result["change_percent"] = round((cur_avg - prev_avg) / prev_avg * 100, 2)

    return result


def _downsample(
    rows: list[dict[str, str]],
    start: int,
    end: int,
    max_points: int,
    mode: str,
) -> tuple[list[list[float]], dict[str, float]]:
    if not rows:
        return [], {}

    bucket_size = max(1.0, (end - start) / max_points)
    buckets: dict[int, list[float]] = {}
    values: list[float] = []

    for row in rows:
        try:
            value = float(row["value"])
        except (TypeError, ValueError):
            continue
        values.append(value)
        idx = int((int(row["clock"]) - start) / bucket_size)
        buckets.setdefault(idx, []).append(value)

    points: list[list[float]] = []
    for idx in sorted(buckets):
        chunk = buckets[idx]
        if mode == "min":
            point = min(chunk)
        elif mode == "max":
            point = max(chunk)
        elif mode == "last":
            point = chunk[-1]
        else:
            point = sum(chunk) / len(chunk)
        points.append([int(start + idx * bucket_size), round(point, 4)])

    if not values:
        return points, {}

    stats = {
        "min": round(min(values), 4),
        "max": round(max(values), 4),
        "avg": round(sum(values) / len(values), 4),
        "last": round(values[-1], 4),
    }
    return points, stats


def _fetch_trends(
    client: ZabbixClient,
    itemid: str,
    time_from: int,
    time_till: int,
) -> list[dict[str, str]]:
    """Hourly aggregates, shaped like history rows (clock/value)."""
    trends = client.call(
        "trend.get",
        {
            "output": ["clock", "value_min", "value_avg", "value_max"],
            "itemids": [itemid],
            "time_from": time_from,
            "time_till": time_till,
        },
    )
    rows: list[dict[str, str]] = []
    for trend in trends:
        value = trend.get("value_avg")
        try:
            float(value)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            continue
        rows.append({"clock": trend["clock"], "value": value})
    rows.sort(key=lambda r: int(r["clock"]))
    return rows


def get_maintenance(client: ZabbixClient, *, hostid: str | None = None) -> list[dict[str, Any]]:
    """Maintenance windows with affected hosts and groups."""
    params: dict[str, Any] = {
        "output": [
            "maintenanceid",
            "name",
            "maintenance_type",
            "active_since",
            "active_till",
            "description",
        ],
        "selectHosts": ["host"],
        "selectGroups": ["name"],
    }
    if hostid:
        params["hostids"] = [hostid]
    return client.call("maintenance.get", params)


def get_problem_details(client: ZabbixClient, eventid: str) -> dict[str, Any]:
    """Everything we know about one problem event."""
    events = client.call(
        "event.get",
        {
            "eventids": [eventid],
            "output": ["eventid", "clock", "name", "severity", "value", "objectid", "acknowledged"],
            "selectTags": ["tag", "value"],
            "selectAcknowledges": ["message", "clock", "action"],
        },
    )
    if not events:
        raise ValueError(f"event {eventid} not found")
    event = events[0]

    triggers = client.call(
        "trigger.get",
        {
            "triggerids": [event["objectid"]],
            "output": ["triggerid", "description", "expression", "priority", "status"],
            "selectHosts": ["host"],
        },
    )
    trigger = triggers[0] if triggers else {}

    return {
        "eventid": event["eventid"],
        "name": event["name"],
        "clock": event["clock"],
        "severity": event["severity"],
        "resolved": event["value"] == "1",
        "acknowledged": event.get("acknowledged") == "1",
        "hosts": [h["host"] for h in trigger.get("hosts") or []],
        "expression": trigger.get("expression"),
        "tags": event.get("tags") or [],
        "acknowledges": [
            {"message": a.get("message"), "clock": a.get("clock"), "action": a.get("action")}
            for a in (event.get("acknowledges") or [])[:10]
        ],
    }


def get_host_inventory(client: ZabbixClient, hostid: str) -> dict[str, Any]:
    """Inventory fields of a host (location, OS, owner...)."""
    hosts = client.call(
        "host.get",
        {
            "hostids": [hostid],
            "output": ["host", "name"],
            "selectInventory": [
                "type",
                "os",
                "location",
                "contact",
                "hardware",
                "vendor",
                "serialno_a",
                "notes",
            ],
        },
    )
    if not hosts:
        raise ValueError(f"host {hostid} not found")
    host = hosts[0]
    inventory = {
        key: value
        for key, value in (host.get("inventory") or {}).items()
        if value not in ("", None)
    }
    return {"host": host["host"], "inventory": inventory}


def get_availability_summary(client: ZabbixClient) -> dict[str, Any]:
    """How many monitored hosts are available / unavailable / unknown."""
    hosts = client.call(
        "host.get",
        {
            "output": ["hostid", "host"],
            "selectInterfaces": ["available", "error"],
            "monitored": True,
        },
    )

    available: list[str] = []
    unavailable: list[str] = []
    unknown: list[str] = []

    for host in hosts:
        states = {i.get("available") for i in host.get("interfaces") or []}
        if "2" in states:
            unavailable.append(host["host"])
        elif "1" in states and "0" not in states:
            available.append(host["host"])
        else:
            unknown.append(host["host"])

    return {
        "total": len(hosts),
        "available": len(available),
        "unavailable": len(unavailable),
        "unknown": len(unknown),
        "unavailable_hosts": unavailable[:20],
        "unknown_hosts": unknown[:20],
    }
