"""Functional tests: user messages and button presses in, bot replies out."""

import json
from collections.abc import Awaitable, Callable

import pytest
from telegram.ext import Application

from bot import main as bot_main
from bot.utils.db import get_user_alerts, get_user_location
from tests.conftest import USER_ID, FakeOpenMeteo, FakeTelegram

Send = Callable[..., Awaitable[None]]
Press = Callable[[str], Awaitable[None]]


def test_main_starts_polling_with_handlers(monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[Application] = []
    monkeypatch.setattr(Application, "run_polling", lambda self: started.append(self))
    bot_main.main()
    assert len(started) == 1
    assert len(started[0].handlers[0]) == 7
    assert get_user_location(USER_ID) is None  # the tables exist


async def test_start_lists_commands(send: Send, telegram: FakeTelegram) -> None:
    await send("/start")
    for command in ("/weather", "/setlocation", "/alerts"):
        assert command in telegram.texts[-1]


async def test_weather_needs_a_location(
    send: Send, telegram: FakeTelegram, open_meteo: FakeOpenMeteo
) -> None:
    await send("/weather")
    assert "set your location first" in telegram.texts[-1]
    assert open_meteo.requests == []


async def test_set_coordinates_then_get_weather(
    send: Send, telegram: FakeTelegram, open_meteo: FakeOpenMeteo
) -> None:
    await send("/location 51.5074 -0.1278")
    assert "Location saved: Lat: 51.51, Lon: -0.13" in telegram.texts[-1]

    await send("/weather")
    _, params = open_meteo.requests[0]
    assert (params["latitude"], params["longitude"]) == (51.5074, -0.1278)
    reply = telegram.texts[-1]
    for expected in (
        "21.5°C (feels like 20.0°C)",
        "24.0°C / 14.0°C",
        "Slight rain",
        "80%",
        "12.0 km/h E",
        "Take an umbrella",
        "Apply sunscreen",
    ):
        assert expected in reply


async def test_set_location_by_city_name(send: Send, telegram: FakeTelegram) -> None:
    # Two words, so this also covers falling through from "<lat> <lon>".
    await send("/location New York")
    assert "Location saved: New York, United States" in telegram.texts[-1]
    assert get_user_location(USER_ID) == (40.71, -74.01, "New York, United States")


async def test_unknown_city_is_not_saved(send: Send, telegram: FakeTelegram) -> None:
    await send("/location Atlantis")
    assert "couldn't find a location for 'Atlantis'" in telegram.texts[-1]
    assert get_user_location(USER_ID) is None


async def test_location_without_arguments_shows_usage(
    send: Send, telegram: FakeTelegram
) -> None:
    await send("/location")
    assert "/location <city name>" in telegram.texts[-1]


async def test_shared_gps_location_is_saved(send: Send) -> None:
    await send(location={"latitude": 1.35, "longitude": 103.82})
    assert get_user_location(USER_ID) == (1.35, 103.82, "Lat: 1.35, Lon: 103.82")


async def test_weather_api_failure_is_reported(
    send: Send, telegram: FakeTelegram, open_meteo: FakeOpenMeteo
) -> None:
    await send("/location 51.5 -0.12")
    open_meteo.status = 500
    await send("/weather")
    assert "couldn't fetch weather data" in telegram.texts[-1]


@pytest.mark.parametrize("command", ["/alerts", "/setlocation"])
async def test_every_menu_button_gets_a_reply(
    send: Send, press: Press, telegram: FakeTelegram, command: str
) -> None:
    await send(command)
    markup = telegram.calls[-1][1]["reply_markup"]
    keyboard = (json.loads(markup) if isinstance(markup, str) else markup)[
        "inline_keyboard"
    ]
    assert keyboard
    for button in (button for row in keyboard for button in row):
        telegram.calls.clear()
        await press(button["callback_data"])
        assert [name for name, _ in telegram.calls] == [
            "answerCallbackQuery",
            "editMessageText",
        ]


async def test_alert_needs_a_location(press: Press, telegram: FakeTelegram) -> None:
    await press("alert_sunny")
    assert "set your location first" in telegram.texts[-1]
    assert get_user_alerts(USER_ID) == []


async def test_alert_lifecycle(
    send: Send, press: Press, telegram: FakeTelegram
) -> None:
    await send("/location 51.5 -0.12")
    for alert in ("alert_sunny", "alert_rain_uv", "alert_forecast_change"):
        await press(alert)

    await press("view_alerts")
    for expected in ("Sunny weather", "reminder at 08:00", "change alert at 18:00"):
        assert expected in telegram.texts[-1]

    await press("delete_alerts")
    await press("view_alerts")
    assert "don't have any active alerts" in telegram.texts[-1]
