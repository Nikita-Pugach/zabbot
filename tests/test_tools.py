"""Unit tests for host and metric resolution."""

from __future__ import annotations

import pytest

from zabbot.agent import tools

HOSTS = [
    {"hostid": "1", "host": "zabbix-agent", "name": "zabbix-agent", "status": "0"},
    {"hostid": "2", "host": "Zabbix server", "name": "Zabbix server", "status": "0"},
]

ITEMS = [
    {"itemid": "10", "name": "CPU utilization", "key_": "system.cpu.util",
     "value_type": "0", "units": "%", "lastvalue": "1.5", "lastclock": "1"},
    {"itemid": "11", "name": "Available memory", "key_": "vm.memory.size[available]",
     "value_type": "3", "units": "B", "lastvalue": "100", "lastclock": "1"},
    {"itemid": "12", "name": "Memory utilization", "key_": "vm.memory.utilization",
     "value_type": "0", "units": "%", "lastvalue": "10", "lastclock": "1"},
    {"itemid": "13", "name": "Free swap space", "key_": "system.swap.free",
     "value_type": "3", "units": "B", "lastvalue": "0", "lastclock": "1"},
    {"itemid": "14", "name": "FS [/]: Space: Used, in %", "key_": "vfs.fs.size[/,pused]",
     "value_type": "0", "units": "%", "lastvalue": "0.4", "lastclock": "1"},
]


def host_get(params):
    search = (params or {}).get("search") or {}
    query = str(search.get("host", "")).lower()
    if not query:
        return HOSTS
    return [host for host in HOSTS if query in host["host"].lower()]


def item_get(params):
    search = (params or {}).get("search") or {}
    query = str(search.get("name", "")).lower()
    if not query:
        return ITEMS
    return [
        item for item in ITEMS
        if query in item["name"].lower() or query in item["key_"].lower()
    ]


def make_client(fake):
    return fake({"host.get": host_get, "item.get": item_get})


def test_exact_host(fake):
    client = make_client(fake)
    assert tools._resolve_host(client, "zabbix-agent")["hostid"] == "1"


def test_single_search_result(fake):
    client = make_client(fake)
    assert tools._resolve_host(client, "agent")["host"] == "zabbix-agent"


def test_russian_host_name(fake):
    client = make_client(fake)
    assert tools._resolve_host(client, "заббикс агент")["host"] == "zabbix-agent"


def test_unknown_host_lists_available(fake):
    client = make_client(fake)
    with pytest.raises(ValueError) as error:
        tools._resolve_host(client, "billing")
    assert "Доступные хосты" in str(error.value)


def test_exact_item(fake):
    client = make_client(fake)
    assert tools._resolve_item(client, "1", "CPU utilization")["itemid"] == "10"


def test_synonym_free_memory(fake):
    client = make_client(fake)
    assert tools._resolve_item(client, "1", "free memory")["name"] == "Available memory"


def test_memory_usage_prefers_memory_over_swap(fake):
    client = make_client(fake)
    assert tools._resolve_item(client, "1", "Memory usage")["name"] == "Memory utilization"


def test_unknown_item_suggests_names(fake):
    client = make_client(fake)
    with pytest.raises(ValueError) as error:
        tools._resolve_item(client, "1", "load average")
    assert "Повтори запрос" in str(error.value)
