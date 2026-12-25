import os
from pathlib import Path

import pytest

os.environ.setdefault("BOT_TOKEN", "123456789:TEST")

from bot.utils.db import init_database  # noqa: E402


@pytest.fixture(autouse=True)
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run each test in an empty directory with a fresh database."""
    monkeypatch.chdir(tmp_path)
    init_database()
