"""Unit tests for the agent's validation helpers."""

from __future__ import annotations

from zabbot.agent.agent import (
    _chart_from_result,
    _claims_without_data,
    _clean,
    _contradicts_status,
    _guard_missing_host,
    _unsupported_percentages,
)


def test_percentages_present_in_data_pass():
    results = ['{"disk": {"value": 0.44}, "cpu": {"value": 2.16}}']
    assert _unsupported_percentages("Диск 0.44 %, CPU 2.16 %", results) == []


def test_invented_percentage_is_caught():
    results = ['{"disk": {"value": 0.44}}']
    assert _unsupported_percentages("Диск 43.67 %", results) == [43.67]


def test_percentage_check_ignores_answers_without_data():
    assert _unsupported_percentages("Всё хорошо", []) == []


def test_status_contradiction_detected():
    results = ['{"status": "enabled"}']
    assert _contradicts_status("Хост отключён", results) is True


def test_status_contradiction_ignores_negation():
    results = ['{"status": "enabled"}']
    assert _contradicts_status("Хост не отключён, всё в порядке", results) is False


def test_claims_without_data_flagged():
    assert _claims_without_data("Всё в порядке, проблем нет", []) is True


def test_claims_with_data_are_allowed():
    assert _claims_without_data("Всё в порядке", ['{"total": 2}']) is False


def test_missing_host_answer_is_replaced():
    results = ["ValueError: Хост «billing» не найден в мониторинге."]
    answer = _guard_missing_host("Произошёл сбой сервиса billing", results)
    assert "не найден в мониторинге" in answer
    assert "не отслеживается" in answer


def test_clean_strips_invented_images():
    assert "png" not in _clean("График: ![x](https://example.com/a.png) готов")
    assert "https" not in _clean("Смотрите https://example.com/chart.png")


def test_clean_never_returns_empty_answer():
    assert _clean("   ") != ""


def test_chart_from_history_points():
    result = (
        '{"host": "zabbix-agent", "item": "CPU utilization", "units": "%",'
        ' "points": [[100, 1.5], [160, 2.0]]}'
    )
    spec = _chart_from_result("get_history", result)
    assert spec is not None
    assert spec["units"] == "%"
    assert len(spec["series"]) == 1
    assert spec["series"][0]["points"][0] == [100, 1.5]


def test_chart_from_multiple_hosts():
    result = (
        '{"host": "все хосты", "item": "CPU utilization", "units": "%",'
        ' "series": [{"host": "a", "points": [[1, 1]]},'
        ' {"host": "b", "points": [[1, 2]]}]}'
    )
    spec = _chart_from_result("get_history", result)
    assert spec is not None
    assert [item["name"] for item in spec["series"]] == ["a", "b"]


def test_chart_ignores_other_tools_and_errors():
    assert _chart_from_result("get_problems", "[]") is None
    assert _chart_from_result("get_history", '{"error": "boom"}') is None
    assert _chart_from_result("get_history", "not json") is None
