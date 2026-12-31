# daddy_zeus
Telegram bot for weather alerts

# Setup Instructions

## 1. Prerequisites
- [pyenv](https://github.com/pyenv/pyenv) (the setup script will install it if missing)
- [curl](https://curl.se/) (for downloading pyenv)

## 2. Environment Setup (Recommended)

Run the provided setup script to automatically:
- Install pyenv (if not present)
- Install Python 3.11.x
- Create a new virtual environment
- Install [uv](https://github.com/astral-sh/uv) (if not present)
- Install all dependencies from `pyproject.toml`

```bash
bash setup.sh
```

After setup, activate your environment with:
```bash
pyenv activate daddy_zeus_env
```

## 3. Configuration

Copy `.env.example` to `.env` and replace `YOUR_TELEGRAM_BOT_TOKEN` with your actual bot token.
`bot/config.py` is no longer used; if you have one, move its token to `.env`.

## 4. Running the Bot

```bash
uv run python -m bot.main
```

Alerts are sent by the bot itself while it is running, so no cron job is needed.
If you set one up for an earlier version, remove it.

## 5. Running the Checks

```bash
uv sync --extra dev
uv run pytest
```

The tests fake Telegram and Open-Meteo, so they need no bot token or network. CI
runs them on every pull request, along with ruff, black, isort, mypy and a secrets
scan. Claude also reviews each pull request when it opens; mention `@claude` in a
PR comment to ask for more.

# Telegram Weather Bot Features

### ✅ Live Weather Data
- Fetches real-time weather data from Open-Meteo
- Shows temperature, conditions, rain probability, wind, humidity
- Displays UV index forecast

### ✅ Sunscreen/Umbrella Reminders
- Sent at 8:00 AM local time, on days that need one
- Recommends umbrella based on rain probability
- Recommends sunscreen based on the day's highest UV index

### ✅ Location-Based Weather
- Users can share location or set coordinates manually
- Stores user preferences in SQLite database
- Shows weather stats for user's location

### ✅ Sunny Weather Alerts
- One notification per sunny spell, about 2 hours before it starts
- Only for daylight hours, and only sent between 7 AM and 9 PM local time
- Based on WMO weather codes (clear or mainly clear)

### ✅ Forecast Change Notifications
- Sent at 6:00 PM local time if tomorrow's forecast changed since the previous evening
- Compares conditions, high temperature (3°C or more) and rain chance (30 points or more)

### ✅ Group Chats
- Add the bot to a group, set a location with `/location London`, then choose alerts with `/alerts`
- Alerts are posted in the group. Each group has its own location and alerts, separate from its members' private ones
- Only group admins can change the group's location or alerts; anyone can use `/weather` and view the alerts
- Location pins shared in a group are ignored

## Bot Commands

- `/start` - Welcome message and instructions
- `/weather` - Get current weather for your location
- `/setlocation` - Set your location (GPS or manual)
- `/location <lat> <lon>` - Set location with coordinates
- `/alerts` - Manage weather alerts
