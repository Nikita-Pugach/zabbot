"""Exercise every agent tool against the stand, without the LLM.

Run: uv run python scripts/tools_check.py
"""

from __future__ import annotations

import json

from zabbot.agent import tools
from zabbot.config import Settings
from zabbot.zabbix.client import ZabbixClient


def call(client: ZabbixClient, name: str, **args) -> object:
    raw = json.dumps(args)
    result = tools.execute(name, raw, client)
    data = json.loads(result)
    size = len(data) if isinstance(data, (list, dict)) else 1
    print(f"\n--- {name}({raw})  [size: {size}]")
    print(result[:600])
    return data


def main() -> None:
    settings = Settings()  # type: ignore[call-arg]
    with ZabbixClient(settings.zabbix_url, token=settings.zabbix_token) as client:
        call(client, "search_hosts", query="agent")
        call(client, "search_hosts", group="Linux servers")
        call(client, "get_availability_summary")

        problems = call(client, "get_problems")
        call(client, "get_problems", severity=4)
        if isinstance(problems, list) and problems:
            # get_problems returns formatted dicts without eventid; fetch raw ids
            raw = client.call(
                "problem.get",
                {"output": ["eventid"], "recent": True, "sortfield": ["eventid"], "limit": 1},
            )
            if raw:
                call(client, "get_problem_details", eventid=raw[0]["eventid"])

        call(client, "get_host_status", host="zabbix-agent")
        call(client, "get_host_inventory", host="zabbix-agent")
        call(client, "get_maintenance")
        call(client, "get_events", hours=24)
        call(client, "get_top_hosts", metric="CPU utilization", limit=5)
        call(client, "get_history", host="zabbix-agent", item="CPU utilization", hours=1, compare=True)
        call(client, "get_history", host="zabbix-agent", item="CPU utilization", hours=200)


if __name__ == "__main__":
    main()
