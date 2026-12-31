import logging
import time
from typing import Any, cast

import aiohttp  # type: ignore

logger = logging.getLogger(__name__)

# Alerts are checked every 15 minutes, but Open-Meteo updates hourly and limits daily
# requests. Just under an hour, so that every fourth check fetches again.
ALERT_FORECAST_TTL = 55 * 60
# Failures are remembered until the next check, so nearby users don't each repeat them
ALERT_FAILURE_TTL = 10 * 60
# Per place: when the entry expires, and the forecast (None if fetching it failed)
_alert_forecasts: dict[tuple[float, float], tuple[float, dict[str, Any] | None]] = {}


async def get_weather_data(lat: float, lon: float) -> dict[str, Any] | None:
    """Fetch weather data from Open-Meteo API"""
    base_url = "https://api.open-meteo.com/v1/forecast"
    params: dict[str, str | float] = {
        "latitude": lat,
        "longitude": lon,
        "current": (
            "temperature_2m,relative_humidity_2m,apparent_temperature,"
            "precipitation_probability,weather_code,wind_speed_10m,"
            "wind_direction_10m,uv_index"
        ),
        "daily": (
            "temperature_2m_max,temperature_2m_min,"
            "precipitation_probability_max,weather_code"
        ),
        "timezone": "auto",
        "forecast_days": 7,
    }
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(base_url, params=params) as response:
                if response.status == 200:
                    data = await response.json()
                    return cast(dict[str, Any], data)
                else:
                    logger.error(f"Open-Meteo API error: {response.status}")
                    return None
    except Exception as e:
        logger.error(f"Error fetching weather data: {e}")
        return None


async def get_uv_forecast(lat: float, lon: float) -> dict[str, Any] | None:
    """Get UV index forecast from Open-Meteo"""
    base_url = "https://api.open-meteo.com/v1/forecast"
    params: dict[str, str | float] = {
        "latitude": lat,
        "longitude": lon,
        "daily": "uv_index_max",
        "timezone": "auto",
        "forecast_days": 7,
    }
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(base_url, params=params) as response:
                if response.status == 200:
                    return cast(dict[str, Any], await response.json())
                return None
    except Exception as e:
        logger.error(f"Error fetching UV data: {e}")
        return None


async def get_alert_forecast(lat: float, lon: float) -> dict[str, Any] | None:
    """Get the hourly and daily forecast that alerts need, for 3 local days.

    Users within about 1 km of each other share one cached forecast."""
    place = lat, lon = round(lat, 2), round(lon, 2)
    now = time.monotonic()
    for key, (expires, _) in list(_alert_forecasts.items()):
        if expires <= now:
            del _alert_forecasts[key]
    if place in _alert_forecasts:
        return _alert_forecasts[place][1]
    _alert_forecasts[place] = (now + ALERT_FAILURE_TTL, None)  # Until it succeeds
    base_url = "https://api.open-meteo.com/v1/forecast"
    params: dict[str, str | float] = {
        "latitude": lat,
        "longitude": lon,
        "hourly": "weather_code,is_day",
        "daily": (
            "weather_code,temperature_2m_max,"
            "precipitation_probability_max,uv_index_max"
        ),
        "timezone": "auto",
        "forecast_days": 3,
    }
    try:
        timeout = aiohttp.ClientTimeout(total=20)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(base_url, params=params) as response:
                if response.status == 200:
                    forecast = cast(dict[str, Any], await response.json())
                    _alert_forecasts[place] = (now + ALERT_FORECAST_TTL, forecast)
                    return forecast
                logger.error(f"Open-Meteo API error (alerts): {response.status}")
                if response.status == 429:  # Rate limited: more requests don't help
                    _alert_forecasts[place] = (now + ALERT_FORECAST_TTL, None)
                return None
    except Exception as e:
        logger.error(f"Error fetching alert forecast: {e!r}")
        return None
