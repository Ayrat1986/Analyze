# File: src/core/user_scope.py
# Repo: Ayrat1986/Analyze
# Version: v1.0
# Date: 2026-12-23
#
# Единый helper для мультипользовательского режима:
#   - OWNER_USER_ID = 1 (личный контур 1+0 bullet)
#   - нормализация time_control -> time_class (bullet / blitz / rapid / correspondence)
#   - обязательные фильтры user_id (+ опционально time_class)
#   - лёгкая проверка SQL на наличие user_id (для тестов/ревью DAO)
#
# Важно:
#   - формулы рейтингов НЕ здесь (см. src/core/метрики.py);
#   - пороги НЕ здесь (см. src/core/пороги.py / data/пороги.json);
#   - смешивать bullet и blitz в одном отчёте запрещено (PROJECT_RULES §16):
#     передавай time_class в scope_where().

from __future__ import annotations

import re
import sqlite3
import time
from typing import Any

OWNER_USER_ID = 1
OWNER_USERNAME_DEFAULT = "Ayrat_1986"
DEFAULT_TIME_CLASS = "bullet"
VALID_TIME_CLASSES = ("bullet", "blitz", "rapid", "correspondence")
USER_SCOPED_TABLES = frozenset({
    "games",
    "blunders",
    "monitoring_log",
    "checkins",
    "trainer_progress",
    "sparring_games",
    "ui_snapshots",
})

_TABLE_REF_RE = re.compile(
    r"\b(?:FROM|JOIN|INTO|UPDATE)\s+([A-Za-z_][A-Za-z0-9_]*)",
    re.IGNORECASE,
)


def assert_user_id(user_id: Any) -> int:
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        raise ValueError(f"user_id должен быть целым числом, получено: {user_id!r}") from None
    if uid <= 0:
        raise ValueError(f"user_id должен быть > 0, получено: {uid}")
    return uid


def validate_time_class(time_class: str) -> str:
    tc = str(time_class or "").strip().lower()
    if tc not in VALID_TIME_CLASSES:
        raise ValueError(
            f"Недопустимый time_class: {time_class!r}. "
            f"Ожидается одно из: {', '.join(VALID_TIME_CLASSES)}"
        )
    return tc


def parse_time_control(time_control: str | None) -> tuple[int | None, int]:
    """Возвращает (base_seconds, increment_seconds)."""
    if not time_control:
        return None, 0
    s = str(time_control).strip().lower().replace(" ", "")
    if not s:
        return None, 0
    if s.endswith("s"):
        try:
            return int(float(s[:-1])), 0
        except ValueError:
            return None, 0
    if "+" in s:
        base_part, inc_part = s.split("+", 1)
    else:
        base_part, inc_part = s, "0"
    try:
        base_val = float(base_part)
        inc_val = float(inc_part or 0)
    except ValueError:
        return None, 0
    # 1, 2, 3, 5, 10 — это минуты; 60, 180, 300 — секунды.
    base_sec = int(base_val * 60) if base_val < 60 else int(base_val)
    inc_sec = int(inc_val)
    return base_sec, inc_sec


def normalize_time_class(time_control: str | None) -> str:
    """
    time_control -> time_class.
    bullet: base < 3 мин (1+0, 1+1, 2+1, 30s, 10s)
    blitz: 3–10 мин (3+0, 3+2, 5+0)
    rapid: 10–30 мин
    correspondence: >= 30 мин / daily
    """
    if time_control and "day" in str(time_control).lower():
        return "correspondence"
    base_sec, _ = parse_time_control(time_control)
    if base_sec is None:
        return DEFAULT_TIME_CLASS
    if base_sec < 180:
        return "bullet"
    if base_sec < 600:
        return "blitz"
    if base_sec < 1800:
        return "rapid"
    return "correspondence"


def ensure_owner_user(
    conn: sqlite3.Connection,
    username: str = OWNER_USERNAME_DEFAULT,
) -> int:
    """Гарантирует наличие владельца (id=1, provider='local')."""
    row = conn.execute(
        "SELECT id FROM users WHERE provider='local' AND provider_user_id='owner'"
    ).fetchone()
    if row:
        return int(row[0])
    row1 = conn.execute("SELECT id FROM users WHERE id=?", (OWNER_USER_ID,)).fetchone()
    now = int(time.time())
    if not row1:
        conn.execute(
            """
            INSERT INTO users (id, provider, provider_user_id, username, created_at, last_seen_at)
            VALUES (?, 'local', 'owner', ?, ?, ?)
            ON CONFLICT(provider, provider_user_id) DO UPDATE SET
                username=excluded.username,
                last_seen_at=excluded.last_seen_at
            """,
            (OWNER_USER_ID, username, now, now),
        )
        return OWNER_USER_ID
    conn.execute(
        """
        INSERT INTO users (provider, provider_user_id, username, created_at, last_seen_at)
        VALUES ('local', 'owner', ?, ?, ?)
        ON CONFLICT(provider, provider_user_id) DO UPDATE SET
            username=excluded.username,
            last_seen_at=excluded.last_seen_at
        """,
        (username, now, now),
    )
    row = conn.execute(
        "SELECT id FROM users WHERE provider='local' AND provider_user_id='owner'"
    ).fetchone()
    return int(row[0]) if row else OWNER_USER_ID


def resolve_user_id(
    conn: sqlite3.Connection,
    provider: str,
    provider_user_id: str,
    username: str,
) -> int:
    """
    Регистрирует/обновляет пользователя (lichess/chesscom) и возвращает его id.
    Для владельца provider='local' возвращает OWNER_USER_ID.
    """
    prov = str(provider or "").strip().lower()
    if prov == "local":
        return ensure_owner_user(conn, username or OWNER_USERNAME_DEFAULT)
    if prov not in ("lichess", "chesscom"):
        raise ValueError(f"Неизвестный provider: {provider!r}")
    puid = str(provider_user_id or "").strip()
    uname = str(username or "").strip()
    if not puid or not uname:
        raise ValueError("provider_user_id и username обязательны")
    now = int(time.time())
    conn.execute(
        """
        INSERT INTO users (provider, provider_user_id, username, created_at, last_seen_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(provider, provider_user_id) DO UPDATE SET
            username=excluded.username,
            last_seen_at=excluded.last_seen_at
        """,
        (prov, puid, uname, now, now),
    )
    row = conn.execute(
        "SELECT id FROM users WHERE provider=? AND provider_user_id=?",
        (prov, puid),
    ).fetchone()
    if not row:
        raise RuntimeError("Не удалось получить user_id после upsert")
    return int(row[0])


def get_user(conn: sqlite3.Connection, user_id: int) -> dict[str, Any] | None:
    uid = assert_user_id(user_id)
    row = conn.execute(
        "SELECT id, provider, provider_user_id, username, created_at, last_seen_at "
        "FROM users WHERE id = ?",
        (uid,),
    ).fetchone()
    if not row:
        return None
    return dict(row)


def scope_where(
    user_id: int,
    time_class: str | None = None,
    alias: str = "",
) -> tuple[str, list[Any]]:
    """
    Возвращает SQL-условие (без 'WHERE') и параметры для фильтрации по user_id
    и (опционально) time_class.

    Пример:
        clause, params = scope_where(1, "bullet", alias="g")
        sql = f"SELECT * FROM games g WHERE {clause} AND g.end_time >= ?"
        rows = conn.execute(sql, [*params, cutoff_ts]).fetchall()
    """
    uid = assert_user_id(user_id)
    prefix = f"{alias}." if alias else ""
    params: list[Any] = [uid]
    clause = f"{prefix}user_id = ?"
    if time_class is not None and str(time_class).strip() != "":
        tc = validate_time_class(time_class)
        clause += f" AND {prefix}time_class = ?"
        params.append(tc)
    return clause, params


def check_query_is_user_scoped(sql: str) -> bool:
    """
    Лёгкая защита для тестов/ревью DAO: если запрос обращается к пользовательской
    таблице, в нём должен присутствовать фильтр `user_id` (или `u.user_id` и т.п.).
    Возвращает True, если запрос безопасен (или не затрагивает пользовательские таблицы).
    """
    if not sql or not str(sql).strip():
        return True
    text = str(sql)
    tables = {m.group(1).lower() for m in _TABLE_REF_RE.finditer(text)}
    touched = tables & USER_SCOPED_TABLES
    if not touched:
        return True
    return "user_id" in text.lower()


def assert_query_is_user_scoped(sql: str) -> None:
    if not check_query_is_user_scoped(sql):
        raise ValueError(
            "Запрос к пользовательским таблицам без фильтра user_id запрещён "
            "(см. docs/MULTI_USER_OAUTH.md §4)"
        )