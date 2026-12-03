"""Explore the stand: find a host, list its items, pull some history.

Run: uv run python scripts/explore.py
"""

from __future__ import annotations

from datetime import datetime

from zabbot.config import Settings
from zabbot.zabbix.client import ZabbixClient
from zabbot.zabbix.queries import find_hosts, find_items, get_history


def fmt_time(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%H:%M:%S")


def main() -> None:
    settings = Settings()  # type: ignore[call-arg]

    with ZabbixClient(settings.zabbix_url, token=settings.zabbix_token) as client:
        hosts = find_hosts(client, "agent")
        print(f"Hosts matching 'agent': {len(hosts)}")
        for host in hosts:
            print(f"  {host['hostid']}  {host['host']}")

        if not hosts:
            raise SystemExit("no hosts found")

        host = hosts[0]
        items = find_items(client, host["hostid"])
        print(f"\nItems of {host['host']}: {len(items)}")
        for item in items[:10]:
            print(f"  {item['name']:<35} {item['key_']:<30} units={item['units']!r}")

        cpu = next((i for i in items if i["key_"] == "system.cpu.util"), None)
        if cpu is None:
            raise SystemExit("CPU utilization item not found")

        print(f"\nHistory for '{cpu['name']}' over the last hour:")
        series = get_history(client, cpu, hours=1, max_points=12)
        print(f"  raw rows: {series['raw_count']}, points: {len(series['points'])}")
        print(f"  stats: {series.get('stats')}")
        for ts, value in series["points"]:
            print(f"    {fmt_time(ts)}  {value:>8} {series['units']}")


if __name__ == "__main__":
    main()
