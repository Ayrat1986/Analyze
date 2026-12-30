# File: src/_common.py
# Repo: Ayrat1986/Analyze
# Version: v1.4
# Date: 2026-12-30
# Изменения v1.4:
#  - Добавлена get_user_username(user_id, conn=None) — её вызывает monitoring.py.
#  - Сохранены v1.3: get_time_classes_for_user(user_id, conn=None, days=None),
#    per-user cache_path, resolve_user_id.
# ============================================================
import json
import os
import sqlite3
import time
from datetime import datetime, timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_FILE = BASE_DIR / "data" / "config.json"
DB_FILE = BASE_DIR / "data" / "chess.db"
REPORTS_DIR = BASE_DIR / "reports"
CACHE_DIR = BASE_DIR / "data" / "cache"
OWNER_USER_ID = 1
DEFAULT_TIME_CLASS = "bullet"
VALID_TIME_CLASSES = ("bullet", "blitz", "rapid", "correspondence")


def load_config():
    if not CONFIG_FILE.exists():
        return {}
    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


CONFIG = load_config()

if os.environ.get("STOCKFISH_PATH"):
    CONFIG["stockfish_path"] = os.environ.get("STOCKFISH_PATH")


def log_start(script_name):
    REPORTS_DIR.mkdir(exist_ok=True)
    with open(REPORTS_DIR / "run_log.txt", "a", encoding="utf-8") as f:
        f.write(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] START {script_name}\n")


def log_end(script_name, status="OK"):
    with open(REPORTS_DIR / "run_log.txt", "a", encoding="utf-8") as f:
        f.write(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] END {script_name} — {status}\n")


def get_owner_username() -> str:
    return str(CONFIG.get("player", "") or "").strip()


def cache_path(user_id: int, name: str) -> Path:
    uid = int(user_id)
    if uid == OWNER_USER_ID:
        return BASE_DIR / "data" / name
    return CACHE_DIR / f"u{uid}" / name


def resolve_user_id(username: str, provider: str = "chesscom") -> int:
    if not username:
        return int(OWNER_USER_ID)

    provider = (provider or "chesscom").strip().lower()
    if provider not in ("local", "chesscom", "lichess"):
        provider = "chesscom"
    username = username.strip()
    if not username:
        return int(OWNER_USER_ID)

    if not DB_FILE.exists():
        return int(OWNER_USER_ID)

    conn = sqlite3.connect(str(DB_FILE))
    try:
        row = conn.execute(
            "SELECT id FROM users WHERE provider=? AND username=? COLLATE NOCASE",
            (provider, username),
        ).fetchone()
        if row:
            return int(row[0])

        now = int(time.time())
        conn.execute(
            """
            INSERT INTO users (provider, provider_user_id, username, created_at, last_seen_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(provider, provider_user_id) DO UPDATE SET
                username = excluded.username,
                last_seen_at = excluded.last_seen_at
            """,
            (provider, username.lower(), username, now, now),
        )
        conn.commit()
        row = conn.execute(
            "SELECT id FROM users WHERE provider=? AND provider_user_id=?",
            (provider, username.lower()),
        ).fetchone()
        return int(row[0]) if row else int(OWNER_USER_ID)
    finally:
        conn.close()


def normalize_time_class(time_control: str | None, fallback: str | None = None) -> str:
    try:
        from core.user_scope import normalize_time_class as _norm
        if time_control:
            return _norm(time_control)
        return fallback or DEFAULT_TIME_CLASS
    except Exception:
        pass
    if not time_control:
        return fallback or DEFAULT_TIME_CLASS
    s = str(time_control).strip().lower()
    if "day" in s:
        return "correspondence"
    base_part = s.split("+", 1)[0]
    if base_part.endswith("s"):
        try:
            base = float(base_part[:-1])
        except ValueError:
            return fallback or DEFAULT_TIME_CLASS
    else:
        try:
            v = float(base_part)
            base = v * 60 if v < 60 else v
        except ValueError:
            return fallback or DEFAULT_TIME_CLASS
    if base < 180:
        return "bullet"
    if base < 600:
        return "blitz"
    if base < 1800:
        return "rapid"
    return "correspondence"


def parse_time_control(time_control: str | None) -> tuple[int | None, int]:
    try:
        from core.user_scope import parse_time_control as _parse
        return _parse(time_control)
    except Exception:
        pass
    if not time_control:
        return None, 0
    s = str(time_control).strip().lower().replace(" ", "")
    if s.endswith("s"):
        try:
            return int(float(s[:-1])), 0
        except ValueError:
            return None, 0
    if "+" in s:
        base, inc = s.split("+", 1)
        try:
            return int(float(base)), int(float(inc))
        except ValueError:
            return None, 0
    try:
        return int(float(s)), 0
    except ValueError:
        return None, 0


def get_user_by_id(user_id: int) -> dict | None:
    if not DB_FILE.exists():
        return None
    conn = sqlite3.connect(str(DB_FILE))
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute(
            "SELECT id, provider, provider_user_id, username FROM users WHERE id=?",
            (int(user_id),),
        ).fetchone()
        return dict(row) if row else None
    except sqlite3.Error:
        return None
    finally:
        conn.close()


def get_user_username(user_id: int, conn: sqlite3.Connection | None = None) -> str | None:
    """Возвращает username пользователя по user_id (или None).

    Поддерживает переданное соединение, чтобы monitoring.py могла работать
    в рамках одной транзакции. Если пользователь не найден и это владелец —
    возвращает username из config.json (для обратной совместимости).
    """
    close_conn = False
    if conn is None:
        if not DB_FILE.exists():
            return get_owner_username() or None if int(user_id) == OWNER_USER_ID else None
        conn = sqlite3.connect(str(DB_FILE))
        close_conn = True
    try:
        row = conn.execute(
            "SELECT username FROM users WHERE id=?",
            (int(user_id),),
        ).fetchone()
        if row and row[0]:
            return str(row[0])
        if int(user_id) == OWNER_USER_ID:
            owner = get_owner_username()
            return owner or None
        return None
    except sqlite3.Error:
        if int(user_id) == OWNER_USER_ID:
            return get_owner_username() or None
        return None
    finally:
        if close_conn:
            conn.close()


def get_active_users() -> list[dict]:
    if not DB_FILE.exists():
        return []
    conn = sqlite3.connect(str(DB_FILE))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT id, provider, provider_user_id, username FROM users ORDER BY id"
        ).fetchall()
        return [dict(r) for r in rows]
    except sqlite3.Error:
        return []
    finally:
        conn.close()


def get_time_classes_for_user(
    user_id: int,
    conn: sqlite3.Connection | None = None,
    days: int | None = None,
) -> list[str]:
    """Возвращает список time_class для пользователя.

    Параметры:
      user_id — id пользователя
      conn    — готовое соединение (если None, открывается новое)
      days    — ограничить окно последними N днями (по end_time)
    """
    close_conn = False
    if conn is None:
        if not DB_FILE.exists():
            return [DEFAULT_TIME_CLASS]
        conn = sqlite3.connect(str(DB_FILE))
        close_conn = True
    try:
        where = ["user_id = ?", "time_class IS NOT NULL"]
        params: list = [int(user_id)]
        if days is not None and int(days) > 0:
            cutoff = int((datetime.now() - timedelta(days=int(days))).timestamp())
            where.append("end_time >= ?")
            params.append(cutoff)
        sql = f"SELECT DISTINCT time_class FROM games WHERE {' AND '.join(where)}"
        rows = conn.execute(sql, params).fetchall()
        vals = [str(r[0]) for r in rows if r[0]]
        return vals or [DEFAULT_TIME_CLASS]
    except sqlite3.Error:
        return [DEFAULT_TIME_CLASS]
    finally:
        if close_conn:
            conn.close()


def max_base_for_time_class(time_class: str) -> int:
    tc = (time_class or DEFAULT_TIME_CLASS).strip().lower()
    if tc == "bullet":
        return 120
    if tc == "blitz":
        return 600
    if tc == "rapid":
        return 1800
    return 86400