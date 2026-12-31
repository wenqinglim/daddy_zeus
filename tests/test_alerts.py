from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

import pytest
from telegram.error import Forbidden, NetworkError  # type: ignore

from bot import alert_scheduler
from bot.utils import db, weather
from tests.conftest import FakeOpenMeteo

ALERT_TIMES = {
    "sunny": "next_sunny_hour",
    "rain_uv": "08:00",
    "forecast_change": "18:00",
}


class FakeWeather:
    """Builds Open-Meteo style responses for the simulated time."""

    def __init__(self, tz: str) -> None:
        self.tz = tz
        self.now = datetime(2026, 6, 1, tzinfo=UTC)
        self.sunny_hours: set[int] = set()
        self.night_hours: set[int] = set()
        self.daily: dict[str, dict[str, Any]] = {}
        self.fetches = 0

    async def fetch(self, lat: float, lon: float) -> dict[str, Any]:
        self.fetches += 1
        local = self.now.astimezone(ZoneInfo(self.tz))
        midnight = local.replace(hour=0, minute=0, second=0, tzinfo=None)
        hours = [midnight + timedelta(hours=h) for h in range(72)]
        days = [(midnight + timedelta(days=d)).date().isoformat() for d in range(3)]
        default = {
            "weather_code": 3,
            "temperature_2m_max": 20.0,
            "precipitation_probability_max": 0,
            "uv_index_max": 1.0,
        }
        offset = local.utcoffset()
        assert offset is not None
        return {
            "timezone": self.tz,
            "utc_offset_seconds": int(offset.total_seconds()),
            "hourly": {
                "time": [h.isoformat(timespec="minutes") for h in hours],
                "weather_code": [0 if h.hour in self.sunny_hours else 3 for h in hours],
                "is_day": [int(h.hour not in self.night_hours) for h in hours],
            },
            "daily": {
                "time": days,
                **{
                    key: [self.daily.get(d, {}).get(key, value) for d in days]
                    for key, value in default.items()
                },
            },
        }


class Sim:
    def __init__(self, tz: str, *alert_types: str) -> None:
        self.weather = FakeWeather(tz)
        self.bot = AsyncMock()
        db.save_user_location(1, "u", 1.0, 2.0, "Town")
        for alert_type in alert_types:
            db.save_alert(1, alert_type, ALERT_TIMES[alert_type], "")

    async def run(self, start: str, hours: float) -> list[tuple[str, str]]:
        """Check every 15 min from local `start`; return (local time, text) sent."""
        tz = ZoneInfo(self.weather.tz)
        now = datetime.fromisoformat(start).replace(tzinfo=tz).astimezone(UTC)
        sent = []
        with patch.object(alert_scheduler, "get_alert_forecast", self.weather.fetch):
            for _ in range(int(hours * 4)):
                self.weather.now = now
                self.bot.send_message.reset_mock()
                await alert_scheduler.process_alerts(self.bot, now)
                for call in self.bot.send_message.call_args_list:
                    local = now.astimezone(tz)
                    sent.append((f"{local:%d %H:%M}", call.kwargs["text"]))
                now += timedelta(minutes=15)
        return sent


@pytest.mark.parametrize(
    "tz", ["UTC", "Europe/London", "Asia/Singapore", "America/New_York", "Asia/Kolkata"]
)
async def test_sunny_sends_once_per_spell_in_local_time(tz: str) -> None:
    sim = Sim(tz, "sunny")
    sim.weather.sunny_hours = {10, 11, 15, 16, 17}
    assert await sim.run("2026-06-01T00:00", 24) == [
        ("01 08:00", "☀️ Sunny weather forecast for Town: 10:00–12:00"),
        ("01 13:00", "☀️ Sunny weather forecast for Town: 15:00–18:00"),
    ]


async def test_clear_day_sends_one_alert_after_quiet_hours() -> None:
    sim = Sim("Europe/London", "sunny")
    sim.weather.sunny_hours = set(range(24))
    sim.weather.night_hours = {0, 1, 2, 3, 4, 21, 22, 23}
    text = "☀️ Sunny weather forecast for Town: until 21:00"
    assert await sim.run("2026-06-01T00:00", 48) == [
        ("01 07:00", text),
        ("02 07:00", text),
    ]


async def test_shifting_forecast_does_not_repeat_sunny_alert() -> None:
    sim = Sim("UTC", "sunny")
    sim.weather.sunny_hours = {12, 13, 14}
    assert len(await sim.run("2026-06-01T10:00", 0.5)) == 1
    sim.weather.sunny_hours = {13, 14, 15}
    assert await sim.run("2026-06-01T10:30", 10) == []


async def test_new_location_gets_its_own_sunny_alert_and_timezone() -> None:
    sim = Sim("UTC", "sunny")
    sim.weather.sunny_hours = {12, 13, 14}
    assert len(await sim.run("2026-06-01T10:00", 1)) == 1
    db.save_user_location(1, "u", 3.0, 4.0, "Elsewhere")
    assert db.get_alert_users()[0].timezone is None
    assert len(await sim.run("2026-06-01T11:00", 1)) == 1


async def test_rain_uv_uses_daily_values_once_at_eight_local() -> None:
    sim = Sim("Asia/Singapore", "rain_uv")
    sim.weather.daily["2026-06-01"] = {
        "precipitation_probability_max": 70,
        "uv_index_max": 7.6,
    }
    sent = await sim.run("2026-06-01T00:00", 48)  # Second day needs no reminder
    assert [when for when, _ in sent] == ["01 08:00"]
    assert "Take an umbrella (70%" in sent[0][1]
    assert "Apply sunscreen (high UV, up to 8)" in sent[0][1]
    # One fetch to learn the timezone, then one per day
    assert sim.weather.fetches == 3


async def test_forecast_change_compares_with_previous_evening() -> None:
    sim = Sim("America/New_York", "forecast_change")
    assert await sim.run("2026-06-01T00:00", 24) == []
    sim.weather.daily["2026-06-03"] = {
        "weather_code": 63,
        "temperature_2m_max": 15.0,
        "precipitation_probability_max": 80,
    }
    sent = await sim.run("2026-06-02T00:00", 48)
    assert [when for when, _ in sent] == ["02 18:00"]
    assert "dry → rain" in sent[0][1]
    assert "20°C → 15°C" in sent[0][1]
    assert "0% → 80%" in sent[0][1]


def fail_first(error: Exception) -> Callable[..., None]:
    outcomes: Iterator[Exception | None] = iter([error])

    def effect(**_: Any) -> None:
        if (outcome := next(outcomes, None)) is not None:
            raise outcome

    return effect


@pytest.mark.parametrize(
    ("alert_type", "start"), [("sunny", "10:00"), ("rain_uv", "08:00")]
)
async def test_failed_send_is_retried(alert_type: str, start: str) -> None:
    sim = Sim("UTC", alert_type)
    sim.weather.sunny_hours = {12, 13}
    sim.weather.daily["2026-06-01"] = {"precipitation_probability_max": 90}
    sim.bot.send_message.side_effect = fail_first(NetworkError("down"))
    # The failed attempt and one retry, then nothing more
    assert len(await sim.run(f"2026-06-01T{start}", 6)) == 2


async def test_blocked_user_is_deactivated_and_others_still_served() -> None:
    sim = Sim("UTC", "rain_uv")
    sim.weather.daily["2026-06-01"] = {"precipitation_probability_max": 90}
    db.save_user_location(2, "v", 1.0, 2.0, "Town")
    db.save_alert(2, "rain_uv", "08:00", "")
    sim.bot.send_message.side_effect = fail_first(Forbidden("blocked"))
    assert len(await sim.run("2026-06-01T08:00", 1)) == 2
    assert [user.user_id for user in db.get_alert_users()] == [2]


async def test_missing_forecast_is_retried_later() -> None:
    sim = Sim("UTC", "rain_uv")
    sim.weather.daily["2026-06-01"] = {"precipitation_probability_max": 90}
    with patch.object(
        alert_scheduler, "get_alert_forecast", AsyncMock(return_value=None)
    ):
        await alert_scheduler.process_alerts(
            sim.bot, datetime(2026, 6, 1, 8, tzinfo=UTC)
        )
    assert len(await sim.run("2026-06-01T08:15", 1)) == 1


async def test_bad_alert_time_does_not_block_other_alerts() -> None:
    sim = Sim("UTC", "sunny")
    db.save_alert(1, "rain_uv", "8am", "")
    sim.weather.sunny_hours = {12, 13}
    assert len(await sim.run("2026-06-01T08:00", 4)) == 1


async def test_daily_alert_is_retried_until_the_forecast_covers_today() -> None:
    sim = Sim("UTC", "rain_uv")
    sim.weather.daily["2026-06-01"] = {"precipitation_probability_max": 90}
    fetch = sim.weather.fetch

    async def without_days(lat: float, lon: float) -> dict[str, Any]:
        forecast = await fetch(lat, lon)
        return forecast | {"daily": {key: [] for key in forecast["daily"]}}

    with patch.object(sim.weather, "fetch", without_days):
        assert await sim.run("2026-06-01T08:00", 0.5) == []
    sent = await sim.run("2026-06-01T08:30", 1)
    assert [when for when, _ in sent] == ["01 08:30"]


@pytest.fixture
def set_clock(monkeypatch: pytest.MonkeyPatch) -> Callable[[float], None]:
    """Set the forecast cache's clock, in minutes."""

    def _set(minutes: float) -> None:
        clock = SimpleNamespace(monotonic=lambda: minutes * 60)
        monkeypatch.setattr(weather, "time", clock)

    return _set


async def test_nearby_users_share_a_forecast_for_an_hour(
    open_meteo: FakeOpenMeteo, set_clock: Callable[[float], None]
) -> None:
    for minutes, lat, requests in (
        (0, 51.501, 1),
        (15, 51.502, 1),
        (45, 51.501, 1),
        (45, 48.85, 2),
        (60, 51.501, 3),
    ):
        set_clock(minutes)
        assert await weather.get_alert_forecast(lat, -0.121) == open_meteo.forecast
        assert len(open_meteo.requests) == requests


@pytest.mark.parametrize(("status", "retry_after"), [(500, 15), (429, 60)])
async def test_failed_fetch_is_not_repeated_at_once(
    open_meteo: FakeOpenMeteo,
    set_clock: Callable[[float], None],
    status: int,
    retry_after: int,
) -> None:
    open_meteo.status = status
    for minutes in (0, 5, retry_after - 10):
        set_clock(minutes)
        assert await weather.get_alert_forecast(51.5, -0.12) is None
    assert len(open_meteo.requests) == 1
    open_meteo.status = 200
    set_clock(retry_after)
    assert await weather.get_alert_forecast(51.5, -0.12) == open_meteo.forecast
