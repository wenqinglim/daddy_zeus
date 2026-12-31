import logging

from telegram.ext import Application  # type: ignore

from bot.alert_scheduler import register_alert_jobs
from bot.handlers.callbacks import register_callback_handlers
from bot.handlers.commands import register_command_handlers
from bot.settings import BOT_TOKEN
from bot.utils.db import init_database

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO
)
# httpx logs every request URL at INFO, and Telegram URLs contain the bot token.
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)


def main() -> None:
    init_database()
    app = Application.builder().token(BOT_TOKEN).build()
    register_command_handlers(app)
    register_callback_handlers(app)
    register_alert_jobs(app)
    logger.info("Starting Weather Bot...")
    app.run_polling()


if __name__ == "__main__":
    main()
