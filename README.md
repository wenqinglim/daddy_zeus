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

Copy `.env.example` to `.env` and replace `YOUR_TELEGRAM_BOT_TOKEN` with your actual bot token:

```bash
cp .env.example .env
```

`bot/config.py` reads the token from `.env` (or from a `BOT_TOKEN` environment
variable, which takes priority). It is tracked by git, so never put the token in it.

> **Upgrading an older clone?** `bot/config.py` used to be an untracked file holding
> your token, and `git pull` overwrites it without warning. Before pulling, copy the
> token into `.env` and move the old `bot/config.py` out of the project.

## 4. Running the Bot

```bash
uv run -m bot.main
```

## 5. Running the Checks

```bash
uv sync --extra dev
uv run pytest
```

The tests fake Telegram and Open-Meteo, so they need no bot token or network. CI
runs them on every pull request, along with ruff, black, isort, mypy and a secrets
scan. Claude also reviews each pull request when it opens; mention `@claude` in a
PR comment to ask for more.

# Setting up Sunny Alert Scheduler (Cron)

To get alerts up to 2 hours before sunny weather, schedule the alert scheduler to run every 60 minutes using cron:

1. Open your crontab:
   ```bash
   crontab -e
   ```
2. Add this line (adjust the path as needed):
   ```cron
   */60 * * * * cd /path/to/your/project && uv run -m bot.alert_scheduler
   ```
   This will check for upcoming sunny weather and send alerts up to 2 hours before, if needed.

# Telegram Weather Bot Features

### ✅ Live Weather Data
- Fetches real-time weather data from Open-Meteo
- Shows temperature, conditions, rain probability, wind, humidity
- Displays UV index forecast

### ✅ Sunscreen/Umbrella Reminders
- Daily alerts at 8:00 AM
- Recommends umbrella based on rain probability
- Recommends sunscreen based on UV index

### ✅ Location-Based Weather
- Users can share location or set coordinates manually
- Stores user preferences in SQLite database
- Shows weather stats for user's location

### ✅ Sunny Weather Alerts
- Configurable alerts for sunny weather
- Morning notifications when sunny weather is forecast
- Based on WMO weather codes

### ✅ Forecast Change Notifications
- Evening alerts about forecast changes
- Notifies users about updates to tomorrow's weather
- Helps users stay informed about changing conditions

## Bot Commands

- `/start` - Welcome message and instructions
- `/weather` - Get current weather for your location
- `/setlocation` - Set your location (GPS or manual)
- `/location <lat> <lon>` - Set location with coordinates
- `/alerts` - Manage weather alerts
