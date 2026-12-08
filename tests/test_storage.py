"""Storage tests: sessions, messages and isolation between users."""

from __future__ import annotations

import pytest

from zabbot.storage import Storage


@pytest.fixture
def store(tmp_path):
    return Storage(tmp_path / "test.db")


def test_create_and_list(store):
    session_id = store.create_session("admin", "что сейчас сломано?")
    sessions = store.list_sessions("admin")
    assert len(sessions) == 1
    assert sessions[0]["id"] == session_id
    assert sessions[0]["title"] == "что сейчас сломано?"


def test_title_is_truncated(store):
    store.create_session("admin", "x" * 200)
    assert len(store.list_sessions("admin")[0]["title"]) <= 80


def test_messages_roundtrip(store):
    session_id = store.create_session("admin", "q")
    store.add_message(session_id, "user", "привет")
    store.add_message(session_id, "assistant", "здравствуйте")
    messages = store.get_messages("admin", session_id)
    assert [m["role"] for m in messages] == ["user", "assistant"]
    assert messages[0]["content"] == "привет"


def test_sessions_are_isolated(store):
    session_id = store.create_session("admin", "q")
    assert store.get_messages("other", session_id) is None
    assert store.list_sessions("other") == []
    assert store.delete_session("other", session_id) is False


def test_delete_removes_messages(store):
    session_id = store.create_session("admin", "q")
    store.add_message(session_id, "user", "привет")
    assert store.delete_session("admin", session_id) is True
    assert store.get_messages("admin", session_id) is None


def test_list_is_ordered_by_activity(store):
    first = store.create_session("admin", "first")
    second = store.create_session("admin", "second")
    store.add_message(first, "user", "обновление")
    assert store.list_sessions("admin")[0]["id"] == first
