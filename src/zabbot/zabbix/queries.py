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

MAX_RAW_ROWS = 50_000


def find_hosts(client: ZabbixClient, query: str, *, limit: int = 20) -> list[dict[str, Any]]:
    """Find hosts by name or visible name (substring, case-insensitive)."""
    return client.call(
        "host.get",
        {
            "output": ["hostid", "host", "name", "status"],
            "search": {"host": query, "name": query},
            "searchByAny": True,
            "limit": limit,
        },
    )


def find_items(
    client: ZabbixClient,
    hostid: str,
    query: str | None = None,
    *,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """List items of a host, optionally filtered by name or key substring."""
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


def get_history(
    client: ZabbixClient,
    item: dict[str, Any],
    *,
    hours: float = 1.0,
    max_points: int = 60,
    mode: str = "avg",
) -> dict[str, Any]:
    """Return history of an item, downsampled to at most ``max_points``.

    Zabbix stores raw values only: for a busy item one day is ~86k rows,
    so we bucket them into ``max_points`` intervals and aggregate.
    """
    now = int(time.time())
    start = int(now - hours * 3600)
    value_type = int(item.get("value_type", 0))

    rows = client.call(
        "history.get",
        {
            "output": ["clock", "value"],
            "history": HISTORY_TYPE.get(value_type, 0),
            "itemids": [item["itemid"]],
            "time_from": start,
            "time_till": now,
            "sortfield": "clock",
            "sortorder": "ASC",
            "limit": MAX_RAW_ROWS,
        },
    )

    result: dict[str, Any] = {
        "itemid": item["itemid"],
        "name": item.get("name"),
        "units": item.get("units", ""),
        "from": start,
        "to": now,
        "raw_count": len(rows),
        "points": [],
    }

    if not rows:
        return result

    # Text-like values are not numeric: return the last few as-is.
    if value_type not in NUMERIC_TYPES:
        result["points"] = [[int(r["clock"]), r["value"]] for r in rows[-max_points:]]
        return result

    result["points"], result["stats"] = _downsample(rows, start, now, max_points, mode)
    return result


def _downsample(
    rows: list[dict[str, str]],
    start: int,
    end: int,
    max_points: int,
    mode: str,
) -> tuple[list[list[float]], dict[str, float]]:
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

    stats = {
        "min": round(min(values), 4),
        "max": round(max(values), 4),
        "avg": round(sum(values) / len(values), 4),
        "last": round(values[-1], 4),
    }
    return points, stats


def get_problems(client: ZabbixClient, *, limit: int = 50) -> list[dict[str, Any]]:
    """Currently open problems, newest first."""
    return client.call(
        "problem.get",
        {
            "output": ["eventid", "name", "severity", "clock", "acknowledged"],
            "recent": True,
            "sortfield": ["eventid"],
            "sortorder": "DESC",
            "limit": limit,
        },
    )
