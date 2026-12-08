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


def test_rename_changes_title(store):
    session_id = store.create_session("admin", "старое")
    assert store.rename_session("admin", session_id, "новое") is True
    assert store.list_sessions("admin")[0]["title"] == "новое"
    assert store.get_session("admin", session_id)["title"] == "новое"


def test_rename_trims_and_truncates(store):
    session_id = store.create_session("admin", "q")
    store.rename_session("admin", session_id, "  " + "x" * 200 + "  ")
    assert store.get_session("admin", session_id)["title"] == "x" * 80


def test_rename_is_isolated(store):
    session_id = store.create_session("admin", "q")
    assert store.rename_session("other", session_id, "взлом") is False
    assert store.rename_session("admin", "missing", "x") is False
    assert store.get_session("admin", session_id)["title"] == "q"
