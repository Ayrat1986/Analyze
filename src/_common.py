# File: src/_common.py
# Repo: Ayrat1986/Analyze
# Version: v1.1
# Date: 2026-12-24
# Изменения v1.1:
#  - Мультипользовательские helpers: active user_id / time_class, users из chess.db,
#    username для user_id, список активных пользователей и контролей.
#  - Сохранена обратная совместимость: CONFIG, BASE_DIR, CONFIG_FILE, REPORTS_DIR.
# ============================================================
import json
import os
import sqlite3
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_FILE = BASE_DIR / "data" / "config.json"
DB_FILE = BASE_DIR / "data" / "chess.db"
REPORTS_DIR = BASE_DIR / "reports"

OWNER_USER_ID = 1
DEFAULT_TIME_CLASS = "bullet"
VALID_TIME_CLASSES = ("bullet", "blitz", "rapid", "correspondence")


def load_config():
    if not CONFIG_FILE.exists():
        return {}
    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


CONFIG = load_config()

# ФИКС: Если на сервере GitHub передан путь, используем его
if os.environ.get("STOCKFISH_PATH"):
    CONFIG["stockfish_path"] = os.environ.get("STOCKFISH_PATH")


def log_start(script_name):
    REPORTS_DIR.mkdir(exist_ok=True)
    with open(REPORTS_DIR / "run_log.txt", "a", encoding="utf-8") as f:
        f.write(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] START {script_name}\n")


def log_end(script_name, status="OK"):
    with open(REPORTS_DIR / "run_log.txt", "a", encoding="utf-8") as f:
        f.write(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] END   {script_name} — {status}\n")


def get_owner_username() -> str:
    return str(CONFIG.get("player", "") or "").strip()


def normalize_time_class(time_control: str | None, fallback: str | None = None) -> str:
    """time_control -> bullet/blitz/rapid/correspondence (fallback при неизвестном)."""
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
    """Возвращает (base_seconds, increment_seconds)."""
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
    parts = s.split("+", 1)
    base_part = parts[0]
    inc_part = parts[1] if len(parts) > 1 else "0"
    try:
        b, i = float(base_part), float(inc_part or 0)
    except ValueError:
        return None, 0
    base = int(b * 60) if b < 60 else int(b)
    return base, int(i)


def max_base_for_time_class(time_class: str | None) -> int:
    """Максимальная база (сек) для фильтра Chess.com API по time_class."""
    tc = str(time_class or DEFAULT_TIME_CLASS).strip().lower()
    if tc == "bullet":
        return 120
    if tc == "blitz":
        return 600
    if tc == "rapid":
        return 1800
    if tc == "correspondence":
        return 86400 * 30
    return 120


def get_active_user_id() -> int:
    raw = os.environ.get("ANALYZE_USER_ID", "").strip()
    try:
        uid = int(raw)
        if uid > 0:
            return uid
    except ValueError:
        pass
    return OWNER_USER_ID


def get_active_time_class() -> str:
    raw = str(os.environ.get("ANALYZE_TIME_CLASS", "") or "").strip().lower()
    if raw in VALID_TIME_CLASSES:
        return raw
    return DEFAULT_TIME_CLASS


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone())


def _table_cols(conn: sqlite3.Connection, table: str) -> set[str]:
    if not _table_exists(conn, table):
        return set()
    return {str(r[1]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def get_user_by_id(user_id: int) -> dict | None:
    uid = int(user_id)
    if uid <= 0:
        uid = OWNER_USER_ID
    if DB_FILE.exists():
        try:
            conn = sqlite3.connect(str(DB_FILE), timeout=10)
            if _table_exists(conn, "users"):
                row = conn.execute(
                    "SELECT id, provider, provider_user_id, username FROM users WHERE id=?",
                    (uid,),
                ).fetchone()
                if row:
                    username = row[3] or ""
                    if row[1] == "local" and get_owner_username():
                        username = get_owner_username()
                    conn.close()
                    return {
                        "id": int(row[0]),
                        "provider": str(row[1]),
                        "provider_user_id": str(row[2]),
                        "username": str(username),
                    }
            conn.close()
        except Exception:
            pass
    if uid == OWNER_USER_ID:
        return {
            "id": OWNER_USER_ID,
            "provider": "local",
            "provider_user_id": "owner",
            "username": get_owner_username(),
        }
    return None


def get_user_username(user_id: int) -> str:
    user = get_user_by_id(user_id)
    if user and user.get("username"):
        return str(user["username"])
    if int(user_id) == OWNER_USER_ID:
        return get_owner_username()
    return ""


def get_active_users() -> list[dict]:
    """Список активных пользователей из users (fallback — владелец из config.json)."""
    users: list[dict] = []
    if DB_FILE.exists():
        try:
            conn = sqlite3.connect(str(DB_FILE), timeout=10)
            if _table_exists(conn, "users"):
                rows = conn.execute(
                    "SELECT id, provider, provider_user_id, username FROM users ORDER BY id"
                ).fetchall()
                for row in rows:
                    provider = str(row[1])
                    username = str(row[3] or "")
                    if provider == "local" and get_owner_username():
                        username = get_owner_username()
                    users.append({
                        "id": int(row[0]),
                        "provider": provider,
                        "provider_user_id": str(row[2]),
                        "username": username,
                    })
            conn.close()
        except Exception:
            pass
    if not users:
        users.append({
            "id": OWNER_USER_ID,
            "provider": "local",
            "provider_user_id": "owner",
            "username": get_owner_username(),
        })
    return users


def get_time_classes_for_user(
    user_id: int,
    conn: sqlite3.Connection | None = None,
    days: int | None = None,
) -> list[str]:
    """Список time_class, встречающихся у пользователя (fallback: bullet)."""
    close = False
    if conn is None:
        if not DB_FILE.exists():
            return [DEFAULT_TIME_CLASS]
        conn = sqlite3.connect(str(DB_FILE), timeout=10)
        close = True
    try:
        if not _table_exists(conn, "games"):
            return [DEFAULT_TIME_CLASS]
        cols = _table_cols(conn, "games")
        if "time_class" not in cols:
            return [DEFAULT_TIME_CLASS]
        where = []
        params: list = []
        if "user_id" in cols:
            where.append("user_id = ?")
            params.append(int(user_id))
        if days is not None and "end_time" in cols:
            import time as _t
            where.append("end_time >= ?")
            params.append(int(_t.time()) - int(days) * 86400)
        where_sql = (" WHERE " + " AND ".join(where)) if where else ""
        rows = conn.execute(
            f"SELECT DISTINCT time_class FROM games{where_sql} ORDER BY time_class",
            params,
        ).fetchall()
        tcs = [str(r[0]) for r in rows if r[0]]
        return tcs or [DEFAULT_TIME_CLASS]
    finally:
        if close:
            conn.close()