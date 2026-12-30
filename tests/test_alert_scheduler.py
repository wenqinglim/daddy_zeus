"""Functional tests for the cron job that sends sunny-weather alerts."""

from datetime import UTC, datetime, timedelta

import pytest
from telegram import Bot

from bot import alert_scheduler
from bot.utils.db import deactivate_user_alerts, save_alert, save_user_location
from tests.conftest import FakeOpenMeteo, FakeTelegram

CLEAR, RAIN = 0, 61


@pytest.fixture(autouse=True)
def subscribed_user(monkeypatch: pytest.MonkeyPatch, telegram: FakeTelegram) -> None:
    monkeypatch.setattr(
        alert_scheduler, "Bot", lambda token: Bot(token, request=telegram)
    )
    save_user_location(42, "zeus", 51.5, -0.12, "London")
    save_alert(42, "sunny", "next_sunny_hour", "clear_sky")


def set_forecast(open_meteo: FakeOpenMeteo, hours_ahead: int, code: int) -> str:
    """Forecast one hour of weather and return its time as the alert shows it."""
    time = datetime.now(UTC) + timedelta(hours=hours_ahead)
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


def test_weather_api_failure_does_not_crash(
    telegram: FakeTelegram, open_meteo: FakeOpenMeteo
) -> None:
    open_meteo.status = 500
    alert_scheduler.main()
    assert telegram.calls == []
