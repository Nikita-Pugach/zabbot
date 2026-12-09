"""Unit tests for the Zabbix query layer."""

from __future__ import annotations

import time

from zabbot.zabbix import queries


def test_downsample_buckets_and_stats():
    rows = [{"clock": str(1000 + i * 60), "value": str(i)} for i in range(10)]
    points, stats = queries._downsample(rows, 1000, 1600, max_points=5, mode="avg")

    assert len(points) == 5
    assert stats["min"] == 0.0
    assert stats["max"] == 9.0
    assert stats["last"] == 9.0


def test_downsample_empty_rows():
    points, stats = queries._downsample([], 0, 100, max_points=5, mode="avg")
    assert points == []
    assert stats == {}


def test_history_uses_raw_for_short_ranges(fake):
    client = fake({"history.get": [{"clock": "1000", "value": "1.5"}]})
    item = {"itemid": "10", "name": "CPU", "units": "%", "value_type": "0"}

    result = queries.get_history(client, item, hours=1, max_points=5)

    assert client.methods() == ["history.get"]
    assert result["source"].startswith("history")
    assert result["points"]


def test_history_switches_to_trends_for_long_ranges(fake):
    client = fake(
        {"trend.get": [{"clock": "1000", "value_min": "1", "value_avg": "2", "value_max": "3"}]}
    )
    item = {"itemid": "10", "name": "CPU", "units": "%", "value_type": "0"}

    result = queries.get_history(client, item, hours=200, max_points=5)

    assert "trend.get" in client.methods()
    assert result["source"].startswith("trends")
    assert result["points"]


def test_problems_filter_by_severity_and_group(fake):
    client = fake(
        {
            "problem.get": [{"eventid": "1", "name": "x", "severity": "4",
                             "clock": "1000", "acknowledged": "0", "objectid": "7"}],
            "trigger.get": [{"triggerid": "7", "hosts": [{"host": "web-01"}]}],
        }
    )

    problems = queries.get_problems(client, groupids=["5"], min_severity=4)

    params = next(p for m, p in client.calls if m == "problem.get")
    assert params["severities"] == [4, 5]
    assert params["groupids"] == ["5"]
    assert problems[0]["hosts"] == ["web-01"]


def test_top_items_sorted_and_limited(fake):
    def item_get(params):
        return [
            {"itemid": "1", "name": "CPU utilization", "key_": "k1", "units": "%",
             "lastvalue": "5.0", "lastclock": "1796750000", "hostid": "10", "value_type": "0"},
            {"itemid": "2", "name": "CPU utilization", "key_": "k2", "units": "%",
             "lastvalue": "50.0", "lastclock": "1796750000", "hostid": "11", "value_type": "0"},
            {"itemid": "3", "name": "CPU utilization", "key_": "k3", "units": "",
             "lastvalue": "text", "lastclock": "1796750000", "hostid": "11", "value_type": "4"},
        ]

    client = fake(
        {
            "host.get": [{"hostid": "10"}, {"hostid": "11"}],
            "item.get": item_get,
        }
    )
    # host.get is also used to resolve names; return names for ids.
    client.handlers["host.get"] = lambda params: (
        [{"hostid": "10", "host": "web-01"}, {"hostid": "11", "host": "db-01"}]
        if params and params.get("hostids")
        else [{"hostid": "10"}, {"hostid": "11"}]
    )

    top = queries.get_top_items(client, "CPU utilization", limit=2)

    assert [row["last_value"] for row in top] == [50.0, 5.0]
    assert top[0]["host"] == "db-01"


def test_top_items_skips_items_without_timestamp(fake):
    client = fake(
        {
            "host.get": [{"hostid": "10"}],
            "item.get": [
                {
                    "itemid": "1",
                    "name": "CPU utilization",
                    "key_": "k1",
                    "units": "%",
                    "lastvalue": "5.0",
                    "lastclock": "0",
                    "hostid": "10",
                    "value_type": "0",
                }
            ],
        }
    )

    assert queries.get_top_items(client, "CPU utilization") == []


def _disk_item(key: str) -> dict:
    return {"key_": key, "name": key, "units": "%", "lastvalue": "1"}


def test_disk_prefers_root_over_other_mounts():
    items = [
        _disk_item("vfs.fs.size[/etc/hostname,pused]"),
        _disk_item("vfs.fs.size[/data,pused]"),
        _disk_item("vfs.fs.size[/,pused]"),
    ]
    assert queries._pick_disk_item(items)[0] == "/"


def test_disk_skips_pseudo_mounts_without_root():
    items = [
        _disk_item("vfs.fs.size[/etc/hostname,pused]"),
        _disk_item("vfs.fs.size[/data,pused]"),
    ]
    assert queries._pick_disk_item(items)[0] == "/data"


def test_disk_returns_none_for_only_pseudo_mounts():
    items = [
        _disk_item("vfs.fs.size[/etc/hostname,pused]"),
        _disk_item("vfs.fs.size[/etc/hosts,pused]"),
    ]
    assert queries._pick_disk_item(items) is None


def test_uptime_is_human_readable():
    assert queries._format_uptime(43) == "43 с"
    assert queries._format_uptime(125) == "2 мин 5 с"
    assert queries._format_uptime(3 * 3600 + 12 * 60) == "3 ч 12 мин"
    assert queries._format_uptime(50 * 3600) == "2 дн 2 ч"


def test_host_status_metric_carries_timestamp(fake):
    clock = 1796750000
    client = fake(
        {
            "host.get": [
                {
                    "hostid": "1",
                    "host": "web-01",
                    "name": "web-01",
                    "status": "0",
                    "interfaces": [],
                }
            ],
            "item.get": [
                {
                    "itemid": "10",
                    "name": "CPU utilization",
                    "key_": "system.cpu.util",
                    "units": "%",
                    "lastvalue": "2.5",
                    "lastclock": str(clock),
                    "value_type": "0",
                }
            ],
            "problem.get": [],
        }
    )

    status = queries.get_host_status(client, "1")
    cpu = status["metrics"]["cpu"]

    assert cpu["display"] == "2.5 %"
    assert cpu["clock"] == clock
    assert cpu["updated"] == time.strftime("%d.%m %H:%M", time.localtime(clock))


def test_disabled_host_returns_no_metrics(fake):
    client = fake(
        {
            "host.get": [
                {
                    "hostid": "1",
                    "host": "srv",
                    "name": "srv",
                    "status": "1",
                    "interfaces": [{"available": "0", "error": ""}],
                }
            ],
            "problem.get": [],
        }
    )

    status = queries.get_host_status(client, "1")

    assert status["status"] == "disabled"
    assert status["metrics"] == {}
    assert "note" in status


def test_stale_metric_is_skipped(fake):
    client = fake(
        {
            "host.get": [
                {
                    "hostid": "1",
                    "host": "web-01",
                    "name": "web-01",
                    "status": "0",
                    "interfaces": [],
                }
            ],
            "item.get": [
                {
                    "itemid": "10",
                    "name": "CPU utilization",
                    "key_": "system.cpu.util",
                    "units": "%",
                    "lastvalue": "0",
                    "lastclock": "0",
                    "value_type": "0",
                }
            ],
            "problem.get": [],
        }
    )

    status = queries.get_host_status(client, "1")

    assert "cpu" not in status["metrics"]


def test_problem_labels_are_russian(fake):
    clock = 1796750000
    client = fake(
        {
            "problem.get": [
                {
                    "eventid": "1",
                    "name": "x",
                    "severity": "2",
                    "clock": str(clock),
                    "acknowledged": "0",
                    "objectid": "7",
                }
            ],
            "trigger.get": [{"triggerid": "7", "hosts": [{"host": "web-01"}]}],
        }
    )

    problem = queries.get_problems(client)[0]

    assert problem["severity_label"] == "Предупреждение"
    assert problem["acknowledged_label"] == "не подтверждена"
    assert problem["clock_label"] == time.strftime("%d.%m %H:%M", time.localtime(clock))
