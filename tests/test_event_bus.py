"""Regression tests for event-handler failure visibility."""

import asyncio
import logging

import pytest

from core.event_bus import EventBus, EventType, GameEvent


@pytest.fixture
def isolated_bus():
    bus = EventBus()
    previous = bus._subscribers
    bus._subscribers = {}
    yield bus
    bus._subscribers = previous


@pytest.mark.asyncio
async def test_publish_logs_handler_exception(isolated_bus, caplog):
    async def broken_handler(_event):
        raise RuntimeError("event failure")

    isolated_bus.subscribe(EventType.PLAYER_XP_CHANGED, broken_handler)
    with caplog.at_level(logging.ERROR):
        await isolated_bus.publish(GameEvent(EventType.PLAYER_XP_CHANGED, 1, {}))

    assert "Event handler broken_handler failed" in caplog.text
    assert "event failure" in caplog.text


@pytest.mark.asyncio
async def test_publish_sync_logs_background_exception(isolated_bus, caplog):
    async def broken_handler(_event):
        raise RuntimeError("background event failure")

    isolated_bus.subscribe(EventType.PLAYER_XP_CHANGED, broken_handler)
    with caplog.at_level(logging.ERROR):
        isolated_bus.publish_sync(GameEvent(EventType.PLAYER_XP_CHANGED, 1, {}))
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert "Background event handler failed" in caplog.text
        assert "background event failure" in caplog.text
