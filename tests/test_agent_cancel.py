"""Stopping the agent mid-run."""

from __future__ import annotations

import threading

import pytest

from zabbot.agent.agent import Agent, AgentCancelled


def test_cancelled_before_start():
    cancel = threading.Event()
    cancel.set()
    agent = Agent(None, None)  # nothing is touched before the cancel check
    with pytest.raises(AgentCancelled):
        agent.run("что сейчас сломано?", cancel=cancel)
