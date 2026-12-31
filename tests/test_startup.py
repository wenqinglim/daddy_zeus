import logging
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

from telegram.ext import Application  # type: ignore

from bot import main
from bot.utils import db


def test_main_creates_database_and_schedules_alerts() -> None:
    with sqlite3.connect(db.DB_PATH) as conn:
        conn.execute("DROP TABLE users")
    with patch.object(Application, "run_polling", autospec=True) as run_polling:
        main.main()
    assert db.get_user_location(1) is None  # Table exists again
    app = run_polling.call_args.args[0]
    assert [job.name for job in app.job_queue.jobs()] == ["check_alerts"]


def test_token_urls_are_not_logged() -> None:
    assert not logging.getLogger("httpx").isEnabledFor(logging.INFO)


def test_old_database_is_migrated_with_its_data() -> None:
    with sqlite3.connect("old.db") as conn:
        conn.execute(
            "CREATE TABLE users (user_id INTEGER PRIMARY KEY, username TEXT, "
            "location_lat REAL, location_lon REAL, location_name TEXT)"
        )
        conn.execute("INSERT INTO users VALUES (1, 'u', 51.5, -0.1, 'London')")
    db.init_database("old.db")
    db.init_database("old.db")
    db.save_alert(1, "sunny", "next_sunny_hour", "clear_sky", "old.db")
    assert db.get_alert_users("old.db") == [
        db.AlertUser(1, 51.5, -0.1, "London", None, [("sunny", "next_sunny_hour")])
    ]


def test_same_alert_is_saved_once() -> None:
    for _ in range(3):
        db.save_alert(1, "sunny", "next_sunny_hour", "clear_sky")
    assert len(db.get_user_alerts(1)) == 1
    db.deactivate_user_alerts(1)
    db.save_alert(1, "sunny", "next_sunny_hour", "clear_sky")
    assert len(db.get_user_alerts(1)) == 1


def test_missing_token_is_reported(tmp_path: Path) -> None:
    shutil.copytree(Path(main.__file__).parent, tmp_path / "bot")
    result = subprocess.run(
        [sys.executable, "-m", "bot.main"],
        cwd=tmp_path,
        env={k: v for k, v in os.environ.items() if k != "BOT_TOKEN"},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert "BOT_TOKEN not found" in result.stderr
