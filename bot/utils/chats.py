"""Helpers for settings that belong to a chat: one person's, or a whole group's.

Settings are stored under the chat ID. In a private chat that equals the user's ID.
"""

import logging

from telegram import Chat, Update  # type: ignore
from telegram.error import TelegramError  # type: ignore

logger = logging.getLogger(__name__)

ADMINS_ONLY = "Only group admins can change this group's settings."


def chat_name(chat: Chat) -> str:
    return chat.title or chat.username or chat.first_name or "Unknown"


async def can_change_settings(update: Update) -> bool:
    """Whether the sender may change the chat's settings: in groups, admins only."""
    chat = update.effective_chat
    user = update.effective_user
    if chat is None or user is None:
        return False
    if chat.type == Chat.PRIVATE:
        return True
    # Admins who post anonymously send messages as the group itself
    sender_chat = update.message.sender_chat if update.message else None
    if sender_chat is not None:
        return bool(sender_chat.id == chat.id)
    try:
        # Unlike get_chat_member, this doesn't need the bot to be an admin
        admins = await chat.get_administrators()
    except TelegramError as e:
        logger.error(f"Couldn't get the admins of chat {chat.id}: {e}")
        return False
    return any(admin.user.id == user.id for admin in admins)
