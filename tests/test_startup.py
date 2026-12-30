"""Starts the bot the way the README says to, in a copy with only .env added."""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests.conftest import TOKEN

ROOT = Path(__file__).parent.parent


@pytest.fixture
def fresh_clone(tmp_path: Path) -> Path:
    clone = tmp_path / "clone"
    shutil.copytree(ROOT / "bot", clone / "bot")
    example = (ROOT / ".env.example").read_text()
    (clone / ".env").write_text(example.replace("YOUR_TELEGRAM_BOT_TOKEN", TOKEN))
    return clone


def run(clone: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k != "BOT_TOKEN"}
    # Nothing listens here, so no request can leave the machine.
    env |= dict.fromkeys(("HTTPS_PROXY", "https_proxy"), "http://127.0.0.1:9")
    env |= dict.fromkeys(("NO_PROXY", "no_proxy"), "")
    return subprocess.run(
        [sys.executable, *args],
        cwd=clone,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_readme_runs_both_entry_points_as_modules() -> None:
    commands = re.findall(r"uv run (.*\bbot\b.*)", (ROOT / "README.md").read_text())
    assert commands == ["-m bot.main", "-m bot.alert_scheduler"]


def test_token_is_read_from_env_file(fresh_clone: Path) -> None:
    result = run(fresh_clone, "-c", "from bot.config import *; print(BOT_TOKEN)")
    assert result.stdout.strip() == TOKEN, result.stderr


def test_bot_starts(fresh_clone: Path) -> None:
    result = run(fresh_clone, "-m", "bot.main")
    # It gets as far as calling Telegram, which is unreachable here.
    assert "Starting Weather Bot..." in result.stderr
    assert "telegram.error.NetworkError" in result.stderr
    assert (fresh_clone / "weather_bot.db").exists()


def test_alert_scheduler_runs(fresh_clone: Path) -> None:
    result = run(fresh_clone, "-m", "bot.alert_scheduler")
    assert result.returncode == 0, result.stderr
    assert (fresh_clone / "weather_bot.db").exists()
