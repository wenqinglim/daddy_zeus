"""Sends weather alerts from the bot's job queue.

Every 15 minutes each user's alerts are checked against their local time. An alert is
recorded as handled only after it was sent, so failed sends are retried on later checks.
"""

import logging
from datetime import UTC, date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from telegram import Bot  # type: ignore
from telegram.error import BadRequest, ChatMigrated, Forbidden  # type: ignore
from telegram.ext import Application, ContextTypes  # type: ignore

from bot.utils.db import (
    AlertUser,
    deactivate_user_alerts,
    get_alert_state,
    get_alert_users,
    get_forecast_snapshot,
    migrate_chat,
    save_forecast_snapshot,
    save_user_timezone,
    set_alert_state,
)
from bot.utils.weather import get_alert_forecast

logger = logging.getLogger(__name__)

# How long after its set time a daily alert may still be sent (restarts, retries)
DAILY_ALERT_GRACE = timedelta(hours=2)

SUNNY_CODES = {0, 1}  # Clear sky, mainly clear
SUNNY_LEAD_TIME = timedelta(hours=2)
SUNNY_MIN_REMAINING = timedelta(hours=1)
# Local hours in which sunny alerts may be sent, so sunrise doesn't wake anyone
SUNNY_SEND_FROM_HOUR = 7
SUNNY_SEND_UNTIL_HOUR = 21

TEMP_CHANGE_C = 3
RAIN_CHANGE_POINTS = 30


def register_alert_jobs(app: Application) -> None:
    if app.job_queue is None:
        raise RuntimeError("Install python-telegram-bot with the job-queue extra")
    app.job_queue.run_custom(
        check_alerts_job,
        job_kwargs={
            "trigger": "cron",
            "minute": "*/15",
            "coalesce": True,
            "misfire_grace_time": 600,
        },
        name="check_alerts",
    )


async def check_alerts_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    await process_alerts(context.bot, datetime.now(UTC))


async def process_alerts(bot: Bot, now: datetime) -> None:
    """Send every alert that is due at `now` (timezone-aware)."""
    for user in get_alert_users():
        try:
            await _process_user(bot, user, now)
        except Forbidden:
            # Blocked, kicked, or the group was deleted. Being muted in a group is only
            # a BadRequest, which keeps the alerts.
            logger.info(f"Chat {user.user_id} removed the bot; deactivating alerts")
            deactivate_user_alerts(user.user_id)
        except ChatMigrated as e:
            # The next check sends the alert to the new ID
            logger.info(f"Group {user.user_id} is now {e.new_chat_id}")
            migrate_chat(user.user_id, e.new_chat_id)
        except Exception:
            logger.exception(f"Failed to process alerts for user {user.user_id}")


async def _process_user(bot: Bot, user: AlertUser, now: datetime) -> None:
    forecast = None
    tz_name = user.timezone
    if tz_name is None:
        # First check since the location was set: learn the timezone from the forecast
        forecast = await get_alert_forecast(user.lat, user.lon)
        if forecast is None:
            return
        tz_name = str(forecast["timezone"])
        save_user_timezone(user.user_id, tz_name)

    local_now = now.astimezone(ZoneInfo(tz_name))
    due = [
        alert_type
        for alert_type, alert_time in user.alerts
        if _is_due(user.user_id, alert_type, alert_time, local_now)
    ]
    if not due:
        return
    if forecast is None:
        forecast = await get_alert_forecast(user.lat, user.lon)
        if forecast is None:
            return

    for alert_type in due:
        try:
            if alert_type == "sunny":
                await _send_sunny(bot, user, forecast, now)
            elif alert_type == "rain_uv":
                await _send_rain_uv(bot, user, forecast, local_now.date())
            elif alert_type == "forecast_change":
                await _send_forecast_change(bot, user, forecast, local_now.date())
        except (Forbidden, ChatMigrated):
            raise
        except BadRequest as e:
            if e.message.lower() == "chat not found":
                raise Forbidden(e.message) from e
            logger.warning(f"Failed {alert_type} alert for chat {user.user_id}: {e}")
        except Exception:
            # One failing alert must not block the user's other alerts
            logger.exception(f"Failed {alert_type} alert for user {user.user_id}")


def _is_due(
    user_id: int, alert_type: str, alert_time: str, local_now: datetime
) -> bool:
    if alert_type == "sunny":
        return SUNNY_SEND_FROM_HOUR <= local_now.hour < SUNNY_SEND_UNTIL_HOUR
    try:
        set_time = time.fromisoformat(alert_time)
    except (TypeError, ValueError):
        # Must not block the user's other alerts
        logger.error(f"Bad {alert_type} time {alert_time!r} for user {user_id}")
        return False
    start = datetime.combine(local_now.date(), set_time, tzinfo=local_now.tzinfo)
    if not start <= local_now < start + DAILY_ALERT_GRACE:
        return False
    return get_alert_state(user_id, alert_type) != local_now.date().isoformat()


# --- Sunny weather ---


def find_sunny_spells(forecast: dict[str, Any]) -> list[tuple[datetime, datetime]]:
    """Return (start, end) of each run of consecutive sunny daylight hours."""
    # Alerts look only 2 hours ahead, so a clock change later in the forecast is moot
    tz = timezone(timedelta(seconds=forecast["utc_offset_seconds"]))
    hourly = forecast["hourly"]
    spells: list[tuple[datetime, datetime]] = []
    for time_str, code, is_day in zip(
        hourly["time"], hourly["weather_code"], hourly["is_day"], strict=True
    ):
        if code not in SUNNY_CODES or not is_day:
            continue
        start = datetime.fromisoformat(time_str).replace(tzinfo=tz)
        end = start + timedelta(hours=1)
        if spells and spells[-1][1] == start:
            spells[-1] = (spells[-1][0], end)
        else:
            spells.append((start, end))
    return spells


async def _send_sunny(
    bot: Bot, user: AlertUser, forecast: dict[str, Any], now: datetime
) -> None:
    # State is the end of the last announced spell. Ignoring spells that start before
    # it avoids repeats when the forecast shifts by an hour or so.
    state = get_alert_state(user.user_id, "sunny")
    announced_until = datetime.fromisoformat(state) if state else None
    for start, end in find_sunny_spells(forecast):
        if start - now > SUNNY_LEAD_TIME:
            return
        if end - now < SUNNY_MIN_REMAINING:
            continue
        if announced_until and start <= announced_until:
            continue
        when = f"until {end:%H:%M}" if start <= now else f"{start:%H:%M}–{end:%H:%M}"
        await bot.send_message(
            chat_id=user.user_id,
            text=f"☀️ Sunny weather forecast for {user.location_name}: {when}",
        )
        set_alert_state(user.user_id, "sunny", end.astimezone(UTC).isoformat())
        return


# --- Daily alerts ---


def daily_forecast(forecast: dict[str, Any], day: date) -> dict[str, Any] | None:
    """Return the daily values for one local date, or None if it isn't covered."""
    daily = forecast["daily"]
    try:
        index = daily["time"].index(day.isoformat())
    except ValueError:
        return None
    return {key: values[index] for key, values in daily.items()}


def rain_uv_advice(day: dict[str, Any]) -> list[str]:
    rain = day["precipitation_probability_max"] or 0
    uv = day["uv_index_max"] or 0
    advice = []
    if rain > 60:
        advice.append(f"🌂 Take an umbrella ({rain}% chance of rain)")
    elif rain > 30:
        advice.append(f"🌂 Consider an umbrella ({rain}% chance of rain)")
    if uv >= 6:
        advice.append(f"🧴 Apply sunscreen (high UV, up to {uv:.0f})")
    elif uv >= 3:
        advice.append(f"🧴 Consider sunscreen (moderate UV, up to {uv:.0f})")
    return advice


async def _send_rain_uv(
    bot: Bot, user: AlertUser, forecast: dict[str, Any], today: date
) -> None:
    day = daily_forecast(forecast, today)
    if day is None:
        return  # Not marked as handled: retried until DAILY_ALERT_GRACE ends
    advice = rain_uv_advice(day)
    if advice:
        await bot.send_message(
            chat_id=user.user_id,
            text=f"🌤️ Today in {user.location_name}:\n\n" + "\n".join(advice),
        )
    set_alert_state(user.user_id, "rain_uv", today.isoformat())


def _conditions(code: int | None) -> str | None:
    if code is None:
        return None
    if code >= 95:
        return "thunderstorms"
    if code in (71, 73, 75, 77, 85, 86):
        return "snow"
    if code >= 51:
        return "rain"
    return "dry"


def describe_changes(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    """Describe the significant differences between two forecasts for one day."""
    changes = []
    before, after = _conditions(old["weather_code"]), _conditions(new["weather_code"])
    if before and after and before != after:
        changes.append(f"☁️ Conditions: {before} → {after}")
    t_old, t_new = old["temperature_2m_max"], new["temperature_2m_max"]
    if None not in (t_old, t_new) and abs(t_new - t_old) >= TEMP_CHANGE_C:
        changes.append(f"🌡️ High: {t_old:.0f}°C → {t_new:.0f}°C")
    r_old = old["precipitation_probability_max"]
    r_new = new["precipitation_probability_max"]
    if None not in (r_old, r_new) and abs(r_new - r_old) >= RAIN_CHANGE_POINTS:
        changes.append(f"🌧️ Rain chance: {r_old}% → {r_new}%")
    return changes


async def _send_forecast_change(
    bot: Bot, user: AlertUser, forecast: dict[str, Any], today: date
) -> None:
    # Each evening, remember the forecast for the day after tomorrow. The next evening
    # that day is "tomorrow", and the remembered forecast is what it is compared with.
    day_after = daily_forecast(forecast, today + timedelta(days=2))
    if day_after is not None:
        save_forecast_snapshot(user.user_id, day_after["time"], day_after)

    tomorrow = daily_forecast(forecast, today + timedelta(days=1))
    if tomorrow is None:
        return  # Not marked as handled: retried until DAILY_ALERT_GRACE ends
    previous = get_forecast_snapshot(user.user_id, tomorrow["time"])
    changes = describe_changes(previous, tomorrow) if previous else []
    if changes:
        await bot.send_message(
            chat_id=user.user_id,
            text=(
                f"📅 Tomorrow's forecast for {user.location_name} has changed "
                "since yesterday:\n\n" + "\n".join(changes)
            ),
        )
    set_alert_state(user.user_id, "forecast_change", today.isoformat())
