# File: src/analysis/opponents/common.py
# Repo: Ayrat1986/Analyze
# Version: v26.0
# Date: 2026-12-24
# Изменения v26.0:
#  - Добавлены get_player_for_user(user_id) и get_scope(user_id, time_class, alias).
#  - _style_csv(user_id=OWNER_USER_ID, time_class=DEFAULT_TIME_CLASS):
#    сначала ищет opponent_style_u{uid}_{tc}.csv в latest/, fallback — общий
#    opponent_style.csv (обратная совместимость для владельца bullet).
# ============================================================
import sqlite3
import os
import csv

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
REPORTS_DIR = str(_common.REPORTS_DIR)
AI_LATEST = os.path.join(REPORTS_DIR, "ai_export", "latest")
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


def get_scope(
    user_id: int = OWNER_USER_ID,
    time_class: str = DEFAULT_TIME_CLASS,
    alias: str = "",
) -> tuple[str, list]:
    """
    Возвращает (clause, params) для WHERE:
        is_lag=0 AND is_cheater=0 AND user_id=? AND time_class=?
    """
    tc = validate_time_class(time_class)
    pref = f"{alias}." if alias else ""
    base = f"{pref}is_lag=0 AND {pref}is_cheater=0"
    sc_clause, sc_params = scope_where(int(user_id), tc, alias=alias)
    return f"{base} AND {sc_clause}", list(sc_params)


def _read_style_csv(path: str) -> list[dict] | None:
    if not os.path.exists(path):
        return None
    rows = []
    with open(path, "r", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            try:
                rows.append({
                    "style": r.get("opponent_style", "?"),
                    "games": int(r.get("games", 0)),
                    "wins": int(r.get("wins", 0)),
                    "win_rate": float(str(r.get("win_rate", "0")).replace("%", "")),
                    "my_acpl": float(r.get("my_avg_acpl", 0) or 0),
                })
            except (ValueError, TypeError):
                continue
    return rows


def _style_csv(
    user_id: int = OWNER_USER_ID,
    time_class: str = DEFAULT_TIME_CLASS,
) -> list[dict] | None:
    """
    Читает opponent_style.csv из ai_export/latest.
    Сначала пробует per-user/per-control файл (opponent_style_u<uid>_<tc>.csv),
    затем — общий opponent_style.csv (обратная совместимость для владельца bullet).
    """
    uid = int(user_id) if user_id else OWNER_USER_ID
    tc = validate_time_class(time_class)

    specific = os.path.join(AI_LATEST, f"opponent_style_u{uid}_{tc}.csv")
    rows = _read_style_csv(specific)
    if rows is not None:
        return rows

    return _read_style_csv(os.path.join(AI_LATEST, "opponent_style.csv"))