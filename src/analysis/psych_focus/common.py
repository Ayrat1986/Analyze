# File: src/analysis/psych_focus/common.py
# Repo: Ayrat1986/Analyze
# Version: v26.0
# Date: 2026-12-24
# Изменения v26.0:
#  - Добавлены get_player_for_user(user_id) и get_scope(user_id, time_class, alias).
#  - Импорт _is_player_white из _chess_utils оставлен для обратной совместимости.
# ============================================================
import sqlite3
import os
import _common
from _chess_utils import is_player_white as _is_player_white_util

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
REPORTS_DIR = str(_common.REPORTS_DIR)
PLAYER = _common.CONFIG.get("player", "")


def _conn():
    return sqlite3.connect(DB_FILE)


def get_player_for_user(user_id: int = OWNER_USER_ID) -> str:
    """Возвращает username для указанного user_id (fallback — config.player)."""
    try:
        u = _common.get_user_by_id(int(user_id))
        if u and u.get("username"):
            return str(u["username"])
    except Exception:
        pass
    return PLAYER or ""


def _is_player_white(white: str, player: str | None = None) -> bool:
    """True если player играл белыми (player по умолчанию — из config.json)."""
    who = player if player is not None else PLAYER
    return _is_player_white_util(white, who)


def get_scope(
    user_id: int = OWNER_USER_ID,
    time_class: str = DEFAULT_TIME_CLASS,
    alias: str = "",
) -> tuple[str, list]:
    """
    Возвращает (clause, params):
        is_lag=0 AND is_cheater=0 AND user_id=? AND time_class=?
    """
    tc = validate_time_class(time_class)
    pref = f"{alias}." if alias else ""
    base = f"{pref}is_lag=0 AND {pref}is_cheater=0"
    sc_clause, sc_params = scope_where(int(user_id), tc, alias=alias)
    return f"{base} AND {sc_clause}", list(sc_params)


def get_report_path(name: str) -> str:
    return os.path.join(REPORTS_DIR, name)