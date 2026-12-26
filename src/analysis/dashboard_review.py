# File: src/analysis/dashboard_review.py
# Repo: Ayrat1986/Analyze
# Version: v1.0
# Date: 2026-12-26
#
# Реализация get_recent_games и get_game_review с мультипользовательским
# scope (user_id + time_class). Используется в web_dashboard/pages/15_Review.py
# через фасад analysis/dashboard_helpers.py.
#
# Правила: §16 (не смешивать time_class), §17 (game_rating — из core.метрики),
# §20 (только SELECT — никаких INSERT/REPLACE).

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from analysis.common import _conn
from core.user_scope import (
    OWNER_USER_ID,
    DEFAULT_TIME_CLASS,
    scope_where,
    validate_time_class,
)


def _fmt_reason(reason: str | None) -> str:
    """Человеко-читаемая причина окончания партии (с иконками)."""
    r = str(reason or "").strip().lower()
    if not r:
        return "—"
    if "просроч" in r or "timeout" in r or "time" in r:
        return "⏱ Просрочка"
    if "мат" in r or "mate" in r or "checkmate" in r:
        return "# Мат"
    if "сдач" in r or "resign" in r:
        return "🏳 Сдача"
    if "отключ" in r or "abandon" in r:
        return "⚠ Отключение"
    if "ничья" in r or "draw" in r or "stalemate" in r or "repetition" in r:
        return "½ Ничья"
    return str(reason or "—")


def _date_str(ts: int | float | None) -> str:
    if not ts:
        return "—"
    try:
        return datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%d.%m.%y %H:%M")
    except Exception:
        return "—"


def get_recent_games(
    limit: int = 50,
    user_id: int = OWNER_USER_ID,
    time_class: str = DEFAULT_TIME_CLASS,
) -> list[dict[str, Any]]:
    """
    Список последних партий пользователя (user_id, time_class).
    Возвращает список dict с полями, ожидаемыми 15_Review.py:
      - label  — строка для selectbox
      - url    — chess.com / lichess URL
      - date_str, opponent, opp_rating, my_score, reason_label, acpl,
        white, black, won, draw, reason, my_rating
    """
    tc = validate_time_class(time_class)
    clause, scope_params = scope_where(int(user_id), tc)

    conn = _conn()
    try:
        cur = conn.cursor()
        cur.execute(
            f"""
            SELECT url, end_time, white, black, won, draw, reason,
                   opp_rating, my_rating, acpl, opp_username
            FROM games
            WHERE {clause} AND url IS NOT NULL
            ORDER BY end_time DESC
            LIMIT ?
            """,
            (*scope_params, int(limit)),
        )
        rows = cur.fetchall()
    finally:
        conn.close()

    out: list[dict[str, Any]] = []
    for row in rows:
        (url, end_time, white, black, won, draw, reason,
         opp_rating, my_rating, acpl, opp_username) = row

        if won:
            my_score = "1"
        elif draw:
            my_score = "0.5"
        else:
            my_score = "0"

        dt = _date_str(end_time)
        opp = (opp_username or "?").strip() or "?"
        acpl_int = int(round(acpl)) if acpl else 0

        label = f"{dt} | {opp} ({opp_rating or '?'}) | {my_score} | ACPL {acpl_int}"

        out.append({
            "url": url,
            "label": label,
            "end_time": end_time,
            "date_str": dt,
            "white": white or "",
            "black": black or "",
            "won": int(won or 0),
            "draw": int(draw or 0),
            "reason": reason or "",
            "reason_label": _fmt_reason(reason),
            "my_score": my_score,
            "my_rating": my_rating,
            "opp_rating": opp_rating,
            "acpl": float(acpl) if acpl else 0.0,
            "opponent": opp,
        })
    return out


def get_game_review(
    url: str,
    user_id: int = OWNER_USER_ID,
    time_class: str = DEFAULT_TIME_CLASS,
) -> dict[str, Any] | None:
    """
    Полный разбор одной партии (игры + зевки) для 15_Review.py.
    Возвращает dict или None, если партия не найдена / не принадлежит user_id.

    Поля:
      game: white, black, won, draw, reason, eco, opening, my_rating, opp_rating,
            acpl, acpl_mid, accuracy, max_eval_adv, hist, pgn
      blunders: список dict (move_num, move, loss, pattern_tag, what, time_spent,
                is_my_blunder, fen_before)
    """
    if not url:
        return None

    tc = validate_time_class(time_class)

    conn = _conn()
    try:
        cur = conn.cursor()

        # Партия. Фильтр по user_id + time_class: страница показывает только «свои» партии.
        cur.execute(
            """
            SELECT url, white, black, won, draw, reason, eco, opening,
                   my_rating, opp_rating, acpl, acpl_middlegame,
                   accuracy, max_eval_advantage, eval_history, pgn
            FROM games
            WHERE url = ? AND user_id = ? AND time_class = ?
            """,
            (url, int(user_id), tc),
        )
        row = cur.fetchone()
        if not row:
            return None

        (url_, white, black, won, draw, reason, eco, opening,
         my_rating, opp_rating, acpl, acpl_mid, accuracy,
         max_eval_adv, raw_hist, pgn) = row

        # Eval history
        try:
            hist_raw = json.loads(raw_hist) if raw_hist else []
            hist: list[tuple[int, float]] = []
            for item in hist_raw:
                if isinstance(item, (list, tuple)) and len(item) >= 2:
                    try:
                        hist.append((int(item[0]), float(item[1])))
                    except (TypeError, ValueError):
                        continue
        except Exception:
            hist = []

        # Зевки этой партии
        cur.execute(
            """
            SELECT move_num, move_uci, loss_cp, pattern_tag, what,
                   time_spent, is_my_blunder, fen_before
            FROM blunders
            WHERE game_url = ? AND user_id = ?
            ORDER BY move_num ASC
            """,
            (url, int(user_id)),
        )
        blunders: list[dict[str, Any]] = []
        for (move_num, move_uci, loss_cp, pattern_tag, what,
             time_spent, is_my_blunder, fen_before) in cur.fetchall():
            blunders.append({
                "move_num": int(move_num) if move_num is not None else 0,
                "move": move_uci or "?",
                "loss": int(loss_cp or 0),
                "pattern_tag": pattern_tag or "blunder",
                "what": what or "",
                "time_spent": float(time_spent) if time_spent is not None else 0.0,
                "is_my_blunder": bool(is_my_blunder),
                "fen_before": fen_before,
            })

        return {
            "url": url_,
            "white": white or "",
            "black": black or "",
            "won": bool(won),
            "draw": bool(draw),
            "reason": reason or "",
            "eco": eco or "",
            "opening": opening or "",
            "my_rating": my_rating,
            "opp_rating": opp_rating,
            "acpl": float(acpl) if acpl else 0.0,
            "acpl_mid": float(acpl_mid) if acpl_mid else 0.0,
            "accuracy": float(accuracy) if accuracy else 0.0,
            "max_eval_adv": float(max_eval_adv) if max_eval_adv else 0.0,
            "hist": hist,
            "blunders": blunders,
            "pgn": pgn or "",
        }
    finally:
        conn.close()