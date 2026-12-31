"""Functional tests for the cron job that sends sunny-weather alerts."""

from datetime import UTC, datetime, timedelta, timezone

import pytest
from telegram import Bot

from bot import alert_scheduler
from bot.utils.db import (
    deactivate_user_alerts,
    init_database,
    save_alert,
    save_user_location,
)
from tests.conftest import FakeOpenMeteo, FakeTelegram

CLEAR, RAIN = 0, 61


@pytest.fixture(autouse=True)
def subscribed_user(monkeypatch: pytest.MonkeyPatch, telegram: FakeTelegram) -> None:
    monkeypatch.setattr(
        alert_scheduler, "Bot", lambda token: Bot(token, request=telegram)
    )
    init_database()
    save_user_location(42, "zeus", 51.5, -0.12, "London")
    save_alert(42, "sunny", "next_sunny_hour", "clear_sky")


def set_forecast(
    open_meteo: FakeOpenMeteo, hours_ahead: int, code: int, utc_offset: float = 0
) -> str:
    """Forecast one hour of weather and return its time as the alert shows it.

    Like Open-Meteo with timezone=auto, times are local and carry no offset."""
    local_tz = timezone(timedelta(hours=utc_offset))
    time = datetime.now(UTC).astimezone(local_tz) + timedelta(hours=hours_ahead)
    open_meteo.forecast["utc_offset_seconds"] = int(utc_offset * 3600)
    open_meteo.forecast["hourly"] = {
        "time": [time.strftime("%Y-%m-%dT%H:%M")],
        "weather_code": [code],
    }
    return time.strftime("%H:%M")


def test_sunny_alert_is_sent_only_once(
    telegram: FakeTelegram, open_meteo: FakeOpenMeteo
) -> None:
    time = set_forecast(open_meteo, hours_ahead=3, code=CLEAR)
    alert_scheduler.main()
    alert_scheduler.main()
    [(name, params)] = telegram.calls
    assert name == "sendMessage"
    assert params["chat_id"] == 42
    assert f"London at {time}" in params["text"]


@pytest.mark.parametrize("utc_offset", [8, 5.5, -5])
def test_alert_outside_utc_uses_local_time(
    telegram: FakeTelegram, open_meteo: FakeOpenMeteo, utc_offset: float
) -> None:
    time = set_forecast(open_meteo, 3, CLEAR, utc_offset)
    alert_scheduler.main()
    assert len(telegram.texts) == 1
    assert f"London at {time}" in telegram.texts[0]


@pytest.mark.parametrize("utc_offset", [8, -5])
def test_no_alert_when_only_the_local_clock_matches(
    telegram: FakeTelegram, open_meteo: FakeOpenMeteo, utc_offset: int
) -> None:
    # Three hours ahead if the local time were misread as UTC.
    set_forecast(open_meteo, 3 - utc_offset, CLEAR, utc_offset)
    alert_scheduler.main()
    assert telegram.calls == []


@pytest.mark.parametrize(
    ("hours_ahead", "code"),
    [(3, RAIN), (1, CLEAR), (6, CLEAR), (-1, CLEAR)],
    ids=["not sunny", "too soon", "too far ahead", "already past"],
)
def test_no_alert(
    telegram: FakeTelegram, open_meteo: FakeOpenMeteo, hours_ahead: int, code: int
) -> None:
    set_forecast(open_meteo, hours_ahead, code)
    alert_scheduler.main()
    assert telegram.calls == []


def test_no_alert_after_unsubscribing(
    telegram: FakeTelegram, open_meteo: FakeOpenMeteo
) -> None:
    set_forecast(open_meteo, hours_ahead=3, code=CLEAR)
    deactivate_user_alerts(42)
    alert_scheduler.main()
    assert telegram.calls == []


def test_missing_utc_offset_does_not_crash(
    telegram: FakeTelegram, open_meteo: FakeOpenMeteo
) -> None:
    set_forecast(open_meteo, hours_ahead=3, code=CLEAR)
    del open_meteo.forecast["utc_offset_seconds"]
    alert_scheduler.main()
    assert telegram.calls == []


def test_weather_api_failure_does_not_crash(
    telegram: FakeTelegram, open_meteo: FakeOpenMeteo
) -> None:
    open_meteo.status = 500
    alert_scheduler.main()
    assert telegram.calls == []
