"""Compatibility tests for Telegram retry handling."""

from datetime import timedelta

from core.telegram_utils import retry_after_seconds


def test_retry_after_seconds_supports_legacy_and_timedelta_values():
    assert retry_after_seconds(1) == 1
    assert retry_after_seconds(1.5) == 1.5
    assert retry_after_seconds(timedelta(seconds=2.5)) == 2.5
