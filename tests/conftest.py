"""Fixtures that run the real bot with only its two network edges faked:
the Telegram Bot API and Open-Meteo."""

import json
import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import aiohttp
import pytest
import pytest_asyncio
from telegram import Update
from telegram.ext import Application
from telegram.request import BaseRequest, RequestData

TOKEN = "123456:TEST-TOKEN"
USER_ID = 42
USER = {"id": USER_ID, "is_bot": False, "first_name": "Zeus", "username": "zeus"}
CHAT = {"id": 42, "type": "private"}

# bot/config.py is gitignored, so it is missing in CI. Always replacing it also
# keeps a developer's real token out of the tests.
_config = ModuleType("bot.config")
_config.BOT_TOKEN = TOKEN  # type: ignore[attr-defined]
sys.modules["bot.config"] = _config

from bot.handlers.callbacks import register_callback_handlers  # noqa: E402
from bot.handlers.commands import register_command_handlers  # noqa: E402
from bot.utils.db import init_database  # noqa: E402


class FakeTelegram(BaseRequest):
    """Records Bot API calls instead of sending them."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def initialize(self) -> None: ...

    async def shutdown(self) -> None: ...

    async def do_request(
        self,
        url: str,
        method: str,
        request_data: RequestData | None = None,
        *args: Any,
        **kwargs: Any,
    ) -> tuple[int, bytes]:
        name = url.rsplit("/", 1)[-1]
        params = request_data.parameters if request_data else {}
        result: Any = True
        if name == "getMe":
            result = {"id": 1, "is_bot": True, "first_name": "Bot", "username": "bot"}
        else:
            self.calls.append((name, params))
        if name in ("sendMessage", "editMessageText"):
            result = {"message_id": 1, "date": 0, "chat": CHAT, "text": params["text"]}
        return 200, json.dumps({"ok": True, "result": result}).encode()

    @property
    def texts(self) -> list[str]:
        """Text of every message sent or edited, oldest first."""
        return [params["text"] for _, params in self.calls if "text" in params]


class FakeOpenMeteo:
    """Serves canned forecast and geocoding responses."""

    def __init__(self) -> None:
        self.status = 200
        self.forecast: dict[str, Any] = {
            "current": {
                "temperature_2m": 21.5,
                "apparent_temperature": 20.0,
                "relative_humidity_2m": 55,
                "wind_speed_10m": 12.0,
                "wind_direction_10m": 90,
                "weather_code": 61,
                "uv_index": 7.2,
            },
            "daily": {
                "temperature_2m_max": [24.0],
                "temperature_2m_min": [14.0],
                "precipitation_probability_max": [80],
                "weather_code": [61],
                "uv_index_max": [7.2],
            },
            "hourly": {"time": [], "weather_code": []},
        }
        self.places: dict[str, dict[str, Any]] = {
            "New York": {
                "name": "New York",
                "country": "United States",
                "latitude": 40.71,
                "longitude": -74.01,
            }
        }
        self.requests: list[tuple[str, dict[str, Any]]] = []

    def get(self, url: str, params: dict[str, Any]) -> "FakeResponse":
        self.requests.append((url, params))
        if url == "https://geocoding-api.open-meteo.com/v1/search":
            place = self.places.get(params["name"])
            return FakeResponse(self.status, {"results": [place]} if place else {})
        assert url == "https://api.open-meteo.com/v1/forecast"
        return FakeResponse(self.status, self.forecast)


class FakeResponse:
    def __init__(self, status: int, body: dict[str, Any]) -> None:
        self.status = status
        self.body = body

    async def json(self) -> dict[str, Any]:
        return self.body

    async def __aenter__(self) -> "FakeResponse":
        return self

    async def __aexit__(self, *exc: object) -> None: ...


@pytest.fixture(autouse=True)
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A fresh database per test: DB_PATH is relative to the working directory."""
    monkeypatch.chdir(tmp_path)
    init_database()


@pytest.fixture(autouse=True)
def open_meteo(monkeypatch: pytest.MonkeyPatch) -> FakeOpenMeteo:
    fake = FakeOpenMeteo()
    monkeypatch.setattr(
        aiohttp.ClientSession, "get", lambda self, url, params: fake.get(url, params)
    )
    return fake


@pytest.fixture
def telegram() -> FakeTelegram:
    return FakeTelegram()


@pytest_asyncio.fixture
async def app(telegram: FakeTelegram) -> AsyncIterator[Application]:
    application = Application.builder().token(TOKEN).request(telegram).build()
    register_command_handlers(application)
    register_callback_handlers(application)
    async with application:
        yield application


@pytest.fixture
def send(app: Application) -> Callable[..., Awaitable[None]]:
    """Deliver a user's message, e.g. send("/weather") or send(location={...})."""

    async def _send(text: str | None = None, **fields: Any) -> None:
        message = {"message_id": 1, "date": 0, "chat": CHAT, "from": USER, **fields}
        if text is not None:
            length = len(text.split()[0])
            message["text"] = text
            message["entities"] = [
                {"type": "bot_command", "offset": 0, "length": length}
            ]
        await _process(app, {"message": message})

    return _send


@pytest.fixture
def press(app: Application) -> Callable[[str], Awaitable[None]]:
    """Press the inline button that carries this callback data."""

    async def _press(data: str) -> None:
        message = {"message_id": 1, "date": 0, "chat": CHAT, "text": "menu"}
        query = {
            "id": "1",
            "from": USER,
            "chat_instance": "1",
            "data": data,
            "message": message,
        }
        await _process(app, {"callback_query": query})

    return _press


async def _process(app: Application, payload: dict[str, Any]) -> None:
    errors: list[Exception | None] = []

    async def on_error(_: object, context: Any) -> None:
        errors.append(context.error)

    # The library only logs handler exceptions; surface them as test failures.
    app.add_error_handler(on_error)
    await app.process_update(Update.de_json({"update_id": 1, **payload}, app.bot))
    app.remove_error_handler(on_error)
    if errors and errors[0]:
        raise errors[0]
