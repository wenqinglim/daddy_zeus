import json
import logging
import sqlite3
from typing import Any, NamedTuple, cast

logger = logging.getLogger(__name__)

DB_PATH = "weather_bot.db"

# user_id is the ID of the chat that the settings belong to: a user's own ID for private
# chats, or a (negative) group ID.


class AlertUser(NamedTuple):
    user_id: int
    lat: float
    lon: float
    location_name: str
    timezone: str | None  # IANA name; None until the first forecast is fetched
    alerts: list[tuple[str, str]]  # (alert_type, alert_time)


def init_database(db_path: str = DB_PATH) -> None:
    """Initialize SQLite database for user preferences and alerts."""
    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                location_lat REAL,
                location_lon REAL,
                location_name TEXT,
                timezone TEXT
            )
        """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                alert_type TEXT,
                alert_time TEXT,
                conditions TEXT,
                active BOOLEAN DEFAULT 1,
                FOREIGN KEY (user_id) REFERENCES users (user_id)
            )
        """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS alert_state (
                user_id INTEGER,
                alert_type TEXT,
                state TEXT,
                PRIMARY KEY (user_id, alert_type)
            )
        """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS forecast_snapshots (
                user_id INTEGER,
                target_date TEXT,
                forecast TEXT,
                PRIMARY KEY (user_id, target_date)
            )
        """
        )
        # Databases created before timezones were stored lack this column
        columns = [row[1] for row in cursor.execute("PRAGMA table_info(users)")]
        if "timezone" not in columns:
            cursor.execute("ALTER TABLE users ADD COLUMN timezone TEXT")
        conn.commit()


def save_user_location(
    user_id: int,
    username: str,
    lat: float,
    lon: float,
    location_name: str,
    db_path: str = DB_PATH,
) -> None:
    """Save user location, resetting everything derived from the previous one."""
    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT OR REPLACE INTO users (
                user_id, username, location_lat, location_lon, location_name
            )
            VALUES (?, ?, ?, ?, ?)
        """,
            (user_id, username, lat, lon, location_name),
        )
        cursor.execute("DELETE FROM forecast_snapshots WHERE user_id = ?", (user_id,))
        # Daily alerts keep their state, so moving doesn't send today's a second time
        cursor.execute(
            "DELETE FROM alert_state WHERE user_id = ? AND alert_type = 'sunny'",
            (user_id,),
        )
        conn.commit()


def get_user_location(
    user_id: int, db_path: str = DB_PATH
) -> tuple[float, float, str] | None:
    """Get user location from database."""
    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT location_lat, location_lon, location_name FROM users "
            "WHERE user_id = ?",
            (user_id,),
        )
        result = cursor.fetchone()
        if result is None:
            return None
        lat, lon, location_name = result
        return (float(lat), float(lon), str(location_name))


def save_alert(
    user_id: int,
    alert_type: str,
    alert_time: str,
    conditions: str,
    db_path: str = DB_PATH,
) -> None:
    """Save user alert, unless the same alert is already active."""
    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO alerts (user_id, alert_type, alert_time, conditions)
            SELECT ?, ?, ?, ?
            WHERE NOT EXISTS (
                SELECT 1 FROM alerts
                WHERE user_id = ? AND alert_type = ? AND active = 1
            )
        """,
            (user_id, alert_type, alert_time, conditions, user_id, alert_type),
        )
        conn.commit()


def get_user_alerts(user_id: int, db_path: str = DB_PATH) -> list[tuple[str, str, str]]:
    """Get all active alerts for a user."""
    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT DISTINCT alert_type, alert_time, conditions FROM alerts
            WHERE user_id = ? AND active = 1
        """,
            (user_id,),
        )
        return cursor.fetchall()


def deactivate_user_alerts(user_id: int, db_path: str = DB_PATH) -> None:
    """Deactivate all alerts for a user."""
    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute("UPDATE alerts SET active = 0 WHERE user_id = ?", (user_id,))
        conn.commit()


def migrate_chat(old_id: int, new_id: int, db_path: str = DB_PATH) -> None:
    """Move a chat's settings to its new ID, keeping any the new ID already has."""
    with sqlite3.connect(db_path) as conn:
        for table in ("users", "alerts", "alert_state", "forecast_snapshots"):
            conn.execute(
                f"UPDATE OR IGNORE {table} SET user_id = ? WHERE user_id = ?",
                (new_id, old_id),
            )
            conn.execute(f"DELETE FROM {table} WHERE user_id = ?", (old_id,))


def get_alert_users(db_path: str = DB_PATH) -> list[AlertUser]:
    """Get every user with active alerts, with their distinct (type, time) alerts."""
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT DISTINCT u.user_id, u.location_lat, u.location_lon,
                u.location_name, u.timezone, a.alert_type, a.alert_time
            FROM users u
            JOIN alerts a ON u.user_id = a.user_id
            WHERE a.active = 1
            ORDER BY u.user_id
            """
        ).fetchall()
    users: dict[int, AlertUser] = {}
    for user_id, lat, lon, name, timezone, alert_type, alert_time in rows:
        user = users.setdefault(
            user_id, AlertUser(user_id, lat, lon, name, timezone, [])
        )
        user.alerts.append((alert_type, alert_time))
    return list(users.values())


def save_user_timezone(user_id: int, timezone: str, db_path: str = DB_PATH) -> None:
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE users SET timezone = ? WHERE user_id = ?", (timezone, user_id)
        )


def get_alert_state(
    user_id: int, alert_type: str, db_path: str = DB_PATH
) -> str | None:
    """Get the marker saved when this alert was last handled."""
    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            "SELECT state FROM alert_state WHERE user_id = ? AND alert_type = ?",
            (user_id, alert_type),
        ).fetchone()
    return None if row is None else str(row[0])


def set_alert_state(
    user_id: int, alert_type: str, state: str, db_path: str = DB_PATH
) -> None:
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO alert_state (user_id, alert_type, state) "
            "VALUES (?, ?, ?)",
            (user_id, alert_type, state),
        )


def save_forecast_snapshot(
    user_id: int, target_date: str, forecast: dict[str, Any], db_path: str = DB_PATH
) -> None:
    """Remember a day's forecast, dropping the user's snapshots older than a week."""
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO forecast_snapshots "
            "(user_id, target_date, forecast) VALUES (?, ?, ?)",
            (user_id, target_date, json.dumps(forecast)),
        )
        conn.execute(
            "DELETE FROM forecast_snapshots "
            "WHERE user_id = ? AND target_date < date(?, '-7 days')",
            (user_id, target_date),
        )


def get_forecast_snapshot(
    user_id: int, target_date: str, db_path: str = DB_PATH
) -> dict[str, Any] | None:
    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            "SELECT forecast FROM forecast_snapshots "
            "WHERE user_id = ? AND target_date = ?",
            (user_id, target_date),
        ).fetchone()
    return None if row is None else cast(dict[str, Any], json.loads(row[0]))
