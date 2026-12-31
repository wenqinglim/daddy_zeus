"""Settings, read from environment variables or a .env file."""

from decouple import config  # type: ignore

BOT_TOKEN: str = config("BOT_TOKEN")
