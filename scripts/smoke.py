"""Smoke test: connect to Zabbix and print basic state.

Run: uv run python scripts/smoke.py
"""

from __future__ import annotations

from zabbot.config import Settings
from zabbot.zabbix.client import ZabbixClient, ZabbixError


def main() -> None:
    settings = Settings()  # type: ignore[call-arg]

    with ZabbixClient(
        settings.zabbix_url,
        token=settings.zabbix_token,
        user=settings.zabbix_user,
        password=settings.zabbix_password,
    ) as client:
        try:
            print(f"Zabbix version: {client.version()}")

            hosts = client.hosts()
            print(f"\nHosts ({len(hosts)}):")
            for host in hosts:
                state = "enabled" if host["status"] == "0" else "disabled"
                print(f"  {host['hostid']:>6}  {host['host']:<20} {state}")

            problems = client.problems()
            print(f"\nOpen problems: {len(problems)}")
            for problem in problems[:10]:
                print(f"  [{problem['severity']}] {problem['name']}")

        except ZabbixError as exc:
            raise SystemExit(f"Zabbix request failed: {exc}") from exc


if __name__ == "__main__":
    main()
