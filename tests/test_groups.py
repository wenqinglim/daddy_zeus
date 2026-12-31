"""Runs real Telegram updates through the bot's handlers, with a fake Telegram API."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from telegram import Bot, Update  # type: ignore
from telegram.error import BadRequest, ChatMigrated, Forbidden  # type: ignore
from telegram.ext import Application  # type: ignore

from bot import alert_scheduler
from bot.handlers.callbacks import register_callback_handlers
from bot.handlers.commands import register_command_handlers
from bot.utils import db

GROUP = -100
ADMIN, MEMBER = 1, 2
LONDON = (51.5, -0.1, "London, United Kingdom")


def user(user_id: int) -> dict[str, Any]:
    return {"id": user_id, "is_bot": False, "first_name": f"u{user_id}"}


class Telegram:
    def __init__(self, app: Application) -> None:
        self.app = app
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.admins_error: Exception | None = None

    async def post(self, endpoint: str, data: dict[str, Any], **_: Any) -> Any:
        self.calls.append((endpoint, data))
        if endpoint == "getChatAdministrators":
            if self.admins_error:
                raise self.admins_error
            return [
                {"status": "creator", "user": user(ADMIN), "is_anonymous": False},
            ]
        if endpoint == "sendMessage":
            chat = {"id": data["chat_id"], "type": "group"}
            return {"message_id": 9, "date": 0, "chat": chat, "text": data["text"]}
        return True

    def chat(self, chat_id: int) -> dict[str, Any]:
        if chat_id > 0:
            return {"id": chat_id, "type": "private", "first_name": "u"}
        return {"id": chat_id, "type": "supergroup", "title": "Family"}

    async def message(self, chat_id: int, sender: int, **fields: Any) -> None:
        text = fields.get("text", "")
        if text.startswith("/"):
            length = len(text.split()[0])
            fields["entities"] = [
                {"type": "bot_command", "offset": 0, "length": length}
            ]
        message = {
            "message_id": 1,
            "date": 0,
            "chat": self.chat(chat_id),
            "from": user(sender),
            **fields,
        }
        await self.process({"message": message})

    async def tap(self, chat_id: int, sender: int, data: str) -> None:
        message = {"message_id": 1, "date": 0, "chat": self.chat(chat_id)}
        query = {
            "id": "1",
            "from": user(sender),
            "chat_instance": "1",
            "data": data,
            "message": message,
        }
        await self.process({"callback_query": query})

    async def process(self, update: dict[str, Any]) -> None:
        self.calls.clear()
        await self.app.process_update(
            Update.de_json({"update_id": 1, **update}, self.app.bot)
        )

    def sent(self, endpoint: str) -> list[dict[str, Any]]:
        return [data for name, data in self.calls if name == endpoint]


@pytest.fixture
async def telegram() -> AsyncIterator[Telegram]:
    app = Application.builder().token("123456789:TEST").build()
    register_command_handlers(app)
    register_callback_handlers(app)
    fake = Telegram(app)
    me = {"id": 99, "is_bot": True, "first_name": "Zeus", "username": "zeus_bot"}

    async def post(_: Bot, endpoint: str, data: Any = None, **__: Any) -> Any:
        return me if endpoint == "getMe" else await fake.post(endpoint, data or {})

    with (
        patch.object(Bot, "_post", post),
        patch("bot.handlers.commands.geocode_city", AsyncMock(return_value=LONDON)),
    ):
        await app.initialize()
        yield fake
        await app.shutdown()


async def test_admin_sets_up_alerts_for_the_group(telegram: Telegram) -> None:
    await telegram.message(GROUP, ADMIN, text="/location@zeus_bot London")
    await telegram.tap(GROUP, ADMIN, "alert_sunny")
    assert db.get_alert_users() == [
        db.AlertUser(GROUP, *LONDON, None, [("sunny", "next_sunny_hour")])
    ]
    assert db.get_user_location(ADMIN) is None


@pytest.mark.parametrize("args", ["Paris", "1 2"])
async def test_members_cannot_change_settings(telegram: Telegram, args: str) -> None:
    db.save_user_location(GROUP, "Family", *LONDON)
    db.save_alert(GROUP, "rain_uv", "08:00", "")
    await telegram.message(GROUP, MEMBER, text=f"/location {args}")
    assert "Only group admins" in telegram.sent("sendMessage")[0]["text"]
    for action in ("alert_sunny", "alert_forecast_change", "delete_alerts"):
        await telegram.tap(GROUP, MEMBER, action)
        assert telegram.sent("answerCallbackQuery")[0]["show_alert"]
        assert not telegram.sent("editMessageText")
    assert db.get_user_location(GROUP) == LONDON
    assert [a[0] for a in db.get_user_alerts(GROUP)] == ["rain_uv"]


async def test_members_can_view_alerts(telegram: Telegram) -> None:
    db.save_alert(GROUP, "rain_uv", "08:00", "")
    await telegram.tap(GROUP, MEMBER, "view_alerts")
    assert "Rain/UV" in telegram.sent("editMessageText")[0]["text"]


async def test_changes_are_refused_if_admins_are_unknown(telegram: Telegram) -> None:
    telegram.admins_error = BadRequest("no")
    await telegram.message(GROUP, ADMIN, text="/location London")
    assert db.get_user_location(GROUP) is None


@pytest.mark.parametrize(("sender_chat", "allowed"), [(GROUP, True), (-200, False)])
async def test_anonymous_senders(
    telegram: Telegram, sender_chat: int, allowed: bool
) -> None:
    await telegram.message(
        GROUP,
        1087968824,
        text="/location London",
        sender_chat=telegram.chat(GROUP) | {"id": sender_chat},
    )
    assert (db.get_user_location(GROUP) is not None) == allowed


async def test_location_pins_only_count_in_private(telegram: Telegram) -> None:
    pin = {"latitude": 3.0, "longitude": 4.0}
    await telegram.message(GROUP, ADMIN, location=pin)
    assert db.get_user_location(GROUP) is None
    await telegram.message(ADMIN, ADMIN, location=pin)
    assert db.get_user_location(ADMIN) is not None


async def test_private_chat_needs_no_admin(telegram: Telegram) -> None:
    await telegram.message(MEMBER, MEMBER, text="/location London")
    await telegram.tap(MEMBER, MEMBER, "alert_sunny")
    assert [u.user_id for u in db.get_alert_users()] == [MEMBER]


async def test_upgraded_group_keeps_its_settings(telegram: Telegram) -> None:
    db.save_user_location(GROUP, "Family", *LONDON)
    db.save_alert(GROUP, "sunny", "next_sunny_hour", "")
    db.set_alert_state(GROUP, "sunny", "x")
    await telegram.message(GROUP, ADMIN, migrate_to_chat_id=-1001)
    assert [u.user_id for u in db.get_alert_users()] == [-1001]
    assert db.get_alert_state(-1001, "sunny") == "x"
    assert db.get_user_location(GROUP) is None


async def test_scheduler_posts_to_group_and_handles_id_change_and_removal() -> None:
    db.save_user_location(GROUP, "Family", *LONDON)
    db.save_alert(GROUP, "rain_uv", "08:00", "")
    forecast = {
        "timezone": "UTC",
        "daily": {
            "time": ["2026-06-01", "2026-06-02"],
            "precipitation_probability_max": [90, 90],
            "uv_index_max": [1, 1],
        },
    }
    bot = AsyncMock()
    bot.send_message.side_effect = [ChatMigrated(-1001), None, Forbidden("kicked")]
    with patch.object(
        alert_scheduler, "get_alert_forecast", AsyncMock(return_value=forecast)
    ):
        for day, minute in ((1, 0), (1, 15), (1, 30), (2, 0)):
            now = datetime(2026, 6, day, 8, minute, tzinfo=UTC)
            await alert_scheduler.process_alerts(bot, now)
    chats = [call.kwargs["chat_id"] for call in bot.send_message.call_args_list]
    assert chats == [GROUP, -1001, -1001]
    assert db.get_alert_users() == []


@pytest.mark.parametrize(
    ("error", "kept"),
    [
        (BadRequest("Chat not found"), False),
        (BadRequest("Not enough rights to send text messages to the chat"), True),
    ],
)
async def test_only_an_unreachable_chat_loses_its_alerts(
    error: Exception, kept: bool
) -> None:
    db.save_user_location(GROUP, "Family", *LONDON)
    db.save_alert(GROUP, "rain_uv", "08:00", "")
    forecast = {
        "timezone": "UTC",
        "daily": {
            "time": ["2026-06-01"],
            "precipitation_probability_max": [90],
            "uv_index_max": [1],
        },
    }
    bot = AsyncMock()
    bot.send_message.side_effect = error
    with patch.object(
        alert_scheduler, "get_alert_forecast", AsyncMock(return_value=forecast)
    ):
        await alert_scheduler.process_alerts(bot, datetime(2026, 6, 1, 8, tzinfo=UTC))
    bot.send_message.assert_awaited_once()
    assert bool(db.get_alert_users()) == kept


async def test_missing_location_hint_works_in_groups(telegram: Telegram) -> None:
    await telegram.tap(GROUP, ADMIN, "alert_sunny")
    assert "/location London" in telegram.sent("editMessageText")[0]["text"]
