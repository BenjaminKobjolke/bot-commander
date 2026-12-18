"""Lifecycle tests for XmppAdapter: no bot work may outlive a failed start or a shutdown.

A failed initialize() used to leave the event loop thread running with a bot that
kept reconnecting; every restart by a health monitor added another one.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from bot_commander.adapters.xmpp import XmppAdapter


def _config() -> MagicMock:
    config = MagicMock()
    config.get_bot_setting.side_effect = lambda key, **kw: {
        "jid": "bot@example.com",
        "password": "secret",
        "default_receiver": "user@example.com",
        "allowed_jids": "",
    }.get(key, "")
    return config


@pytest.fixture
def bot() -> Iterator[MagicMock]:
    instance = MagicMock()
    instance.initialize = AsyncMock()
    instance.flush = AsyncMock()
    bot_cls = MagicMock()
    bot_cls.get_instance.return_value = instance
    with (
        patch("bot_commander.adapters.xmpp.XMPP_AVAILABLE", True),
        patch("bot_commander.adapters.xmpp.XmppBot", bot_cls, create=True),
        patch("bot_commander.adapters.xmpp.XmppSettings", MagicMock(), create=True),
    ):
        yield instance


def test_failed_initialize_shuts_bot_and_loop_down(bot: MagicMock) -> None:
    bot.initialize.side_effect = ConnectionError("Connection timed out after 30 seconds")
    adapter = XmppAdapter()

    with pytest.raises(ConnectionError):
        adapter.initialize(_config())

    bot.disconnect.assert_called_once()
    assert adapter._thread is not None
    assert not adapter._thread.is_alive()


def test_reply_after_failed_initialize_queues_nothing(bot: MagicMock) -> None:
    """Work queued on a stopped loop never runs and is never released."""
    bot.initialize.side_effect = ConnectionError("down")
    adapter = XmppAdapter()
    with pytest.raises(ConnectionError):
        adapter.initialize(_config())

    with patch("bot_commander.adapters.xmpp.asyncio.run_coroutine_threadsafe") as schedule:
        adapter.reply("user@example.com", "task finished")
        adapter.send_audio_file("user@example.com", "missing.wav")

    schedule.assert_not_called()


def test_shutdown_cancels_leftover_tasks_and_joins_thread(bot: MagicMock) -> None:
    adapter = XmppAdapter()
    adapter.initialize(_config())
    assert adapter._loop is not None
    leftover = asyncio.run_coroutine_threadsafe(asyncio.sleep(3600), adapter._loop)

    adapter.shutdown()

    assert leftover.cancelled()
    assert adapter._thread is not None
    assert not adapter._thread.is_alive()


def test_repeated_start_stop_leaves_no_threads(bot: MagicMock) -> None:
    threads = []
    for _ in range(5):
        adapter = XmppAdapter()
        adapter.initialize(_config())
        adapter.shutdown()
        threads.append(adapter._thread)

    assert all(thread is not None and not thread.is_alive() for thread in threads)
