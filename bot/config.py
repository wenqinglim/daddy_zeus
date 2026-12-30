"""Settings, read from the environment or .env. Never put secrets in this file."""

from decouple import config  # type: ignore

BOT_TOKEN: str = config("BOT_TOKEN")
