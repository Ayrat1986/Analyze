# File: src/analysis/middlegame/common.py
# Repo: Ayrat1986/Analyze
# Version: v26.0
# Date: 2026-12-24
# Изменения v26.0:
#  - Добавлены get_player_for_user(user_id) и get_scope(user_id, time_class, alias).
#  - get_base_filter() оставлен для обратной совместимости (только is_lag/is_cheater).
# ============================================================
import sqlite3
import os
import json

import _common

try:
    from core.user_scope import (
        OWNER_USER_ID,
        DEFAULT_TIME_CLASS,
        scope_where,
        validate_time_class,
    )
except Exception:
    OWNER_USER_ID = 1
    DEFAULT_TIME_CLASS = "bullet"

    def validate_time_class(tc: str) -> str:
        s = str(tc or DEFAULT_TIME_CLASS).strip().lower()
        return s or DEFAULT_TIME_CLASS

    def scope_where(user_id: int, time_class: str | None = None, alias: str = ""):
        prefix = f"{alias}." if alias else ""
        params = [int(user_id)]
        clause = f"{prefix}user_id = ?"
        if time_class is not None and str(time_class).strip() != "":
            clause += f" AND {prefix}time_class = ?"
            params.append(validate_time_class(time_class))
        return clause, params

DB_FILE = str(_common.BASE_DIR / "data" / "chess.db")
PLAYER = _common.CONFIG.get("player", "")


def _conn():
    return sqlite3.connect(DB_FILE)


def get_base_filter() -> str:
    """Базовый фильтр без user_id/time_class (совместимость)."""
    return "is_lag=0 AND is_cheater=0"


def get_player_for_user(user_id: int = OWNER_USER_ID) -> str:
    """Возвращает username для указанного user_id (fallback — config.player)."""
    try:
        user = _common.get_user_by_id(int(user_id))
        if user and user.get("username"):
            return str(user["username"])
    except Exception:
        pass
    return PLAYER or ""


def get_scope(
    user_id: int = OWNER_USER_ID,
    time_class: str = DEFAULT_TIME_CLASS,
    alias: str = "",
) -> tuple[str, list]:
    """
    Возвращает (clause, params) для WHERE: is_lag=0, is_cheater=0, user_id=?, time_class=?.
    Использование:
        clause, params = get_scope(user_id, time_class)
        cur.execute(f"SELECT ... FROM games WHERE {clause} AND end_time >= ?", (*params, cutoff))
    """
    tc = validate_time_class(time_class)
    pref = f"{alias}." if alias else ""
    base = f"{pref}is_lag=0 AND {pref}is_cheater=0"
    sc_clause, sc_params = scope_where(int(user_id), tc, alias=alias)
    return f"{base} AND {sc_clause}", list(sc_params)


def safe_json_load(raw_data, default=None):
    """Безопасная загрузка JSON."""
    if not raw_data:
        return default if default is not None else []
    try:
        return json.loads(raw_data)
    except (json.JSONDecodeError, TypeError):
        return default if default is not None else []


def get_phase_bounds():
    """Границы фаз в ходах."""
    return {
        "opening": (1, 10),
        "middlegame": (11, 30),
        "endgame": (31, 999),
    }


def get_threshold(key, default):
    """Обертка для получения порогов из core.пороги."""
    from core.пороги import get as get_core_threshold
    return get_core_threshold(key, default)