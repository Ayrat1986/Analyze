# File: src/analysis/dashboard_trends.py
# Repo: Ayrat1986/Analyze
# Version: v26.0
# Date: 2026-12-25
# Изменения v26.0:
#  - Мультипользовательский фильтр: все функции принимают user_id, time_class.
#  - SQL к games/blunders фильтруются через _scope(user_id, time_class, alias).
#  - Composite join blunders↔games (g.user_id = b.user_id, g.url = b.game_url)
#    в get_cascade_trend и get_blunder_map_data.
#  - player берётся через get_player_for_user(user_id) — для player_is_white.
# ============================================================
import json
import statistics
from collections import defaultdict

import _common
from analysis.common import _conn, PLAYER, window_cutoff_ts
from core.метрики import game_rating, speed_rating, combined_rating
from _chess_utils import parse_time_spent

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


def _scope(user_id: int, time_class: str, alias: str = "") -> tuple[str, list]:
    tc = validate_time_class(time_class)
    pref = f"{alias}." if alias else ""
    base = f"{pref}is_lag=0 AND {pref}is_cheater=0"
    sc_clause, sc_params = scope_where(int(user_id), tc, alias=alias)
    return f"{base} AND {sc_clause}", list(sc_params)


def _player_for(user_id: int) -> str:
    try:
        u = _common.get_user_by_id(int(user_id))
        if u and u.get("username"):
            return str(u["username"])
    except Exception:
        pass
    return PLAYER or ""


def get_daily_metrics_trend(
    days: int = 30,
    user_id: int = OWNER_USER_ID,
    time_class: str = DEFAULT_TIME_CLASS,
):
    tc = validate_time_class(time_class)
    clause, scope_params = _scope(user_id, tc)
    player_low = (_player_for(user_id) or "").lower()

    conn = _conn()
    cur = conn.cursor()
    cutoff = window_cutoff_ts(days)

    cur.execute(
        f"""
        SELECT date(end_time, 'unixepoch', '+3 hours') AS day,
               COUNT(*) as n, AVG(acpl) as acpl, AVG(opp_rating) as avg_opp,
               SUM(won) as wins, SUM(draw) as draws, AVG(my_rating) as avg_my_rating
        FROM games
        WHERE {clause} AND my_rating > 0 AND end_time >= ? AND acpl > 0
        GROUP BY day ORDER BY day ASC
        """,
        (*scope_params, cutoff),
    )
    daily_stats = cur.fetchall()

    if not daily_stats:
        conn.close()
        return []

    cur.execute(
        f"""
        SELECT date(end_time, 'unixepoch', '+3 hours') AS day, clocks, white, acpl
        FROM games
        WHERE {clause} AND my_rating > 0 AND end_time >= ? AND acpl > 0
          AND clocks IS NOT NULL AND clocks != '[]'
        """,
        (*scope_params, cutoff),
    )
    time_rows = cur.fetchall()

    times_by_day = defaultdict(list)
    for day, clocks_raw, white, acpl in time_rows:
        try:
            clocks = json.loads(clocks_raw)
            if not clocks:
                continue
        except Exception:
            continue
        player_is_white = (white or "").lower() == player_low
        times = parse_time_spent(clocks, player_is_white)
        if times:
            times_by_day[day].append(sum(times) / len(times))

    result = []
    for day, n, avg_acpl, avg_opp, wins, draws, avg_my_rating in daily_stats:
        if n < 3:
            continue
        win_rate = (wins + 0.5 * draws) / n * 100
        perf = avg_opp + (win_rate / 100 - 0.5) * 800
        gamr = game_rating(avg_acpl)

        times = times_by_day.get(day, [])
        avg_time = statistics.mean(times) if times else 1.20

        speed_r = speed_rating(avg_time)
        comb_r = combined_rating(gamr, speed_r)

        result.append({
            "Дата": day,
            "Игр": n,
            "Wins": wins,
            "Draws": draws,
            "AvgOpp": avg_opp,
            "Rating": round(avg_my_rating) if avg_my_rating else 0,
            "GameR": round(gamr),
            "SpeedR": round(speed_r),
            "CombR": round(comb_r),
            "Perf": round(perf),
            "Delta": round(gamr - speed_r),
            "AvgT": round(avg_time, 2),
            "ACPL": round(avg_acpl, 1),
        })

    conn.close()
    return result


def get_hourly_rhythm(
    user_id: int = OWNER_USER_ID,
    time_class: str = DEFAULT_TIME_CLASS,
):
    tc = validate_time_class(time_class)
    clause, scope_params = _scope(user_id, tc)
    player_low = (_player_for(user_id) or "").lower()

    conn = _conn()
    cur = conn.cursor()
    cur.execute(
        f"""
        SELECT strftime('%H', datetime(end_time, 'unixepoch', '+3 hours')) AS hour,
               COUNT(*) as n, SUM(won) as wins, SUM(draw) as draws,
               AVG(acpl) as acpl, AVG(opp_rating) as avg_opp
        FROM games
        WHERE {clause} AND acpl > 0
        GROUP BY hour HAVING n >= 10 ORDER BY hour
        """,
        scope_params,
    )
    rows = cur.fetchall()
    result = []

    for hour, n, wins, draws, acpl, avg_opp in rows:
        win_rate = (wins + 0.5 * draws) / n * 100
        gamr = game_rating(acpl)

        cur.execute(
            f"""
            SELECT clocks, white
            FROM games
            WHERE {clause} AND acpl > 0
              AND strftime('%H', datetime(end_time, 'unixepoch', '+3 hours')) = ?
              AND clocks IS NOT NULL AND clocks != '[]'
            """,
            (*scope_params, hour),
        )

        times = []
        for clocks_raw, white in cur.fetchall():
            try:
                clocks = json.loads(clocks_raw)
                if not clocks:
                    continue
            except Exception:
                continue
            player_is_white = (white or "").lower() == player_low
            t = parse_time_spent(clocks, player_is_white)
            if t:
                times.append(sum(t) / len(t))

        avg_time = statistics.mean(times) if times else 0
        speed_r = speed_rating(avg_time) if avg_time else 0
        comb_r = combined_rating(gamr, speed_r) if speed_r else 0

        result.append({
            "hour": int(hour),
            "games": n,
            "win_rate": round(win_rate, 1),
            "acpl": round(acpl, 1),
            "avg_time": round(avg_time, 2),
            "gamr": round(gamr),
            "comb_r": round(comb_r),
        })

    conn.close()
    return result


def get_cascade_trend(
    days: int = 30,
    user_id: int = OWNER_USER_ID,
    time_class: str = DEFAULT_TIME_CLASS,
):
    """Возвращает тренд каскадов по дням (оригинальная логика SQL)."""
    tc = validate_time_class(time_class)
    clause_g, scope_params_g = _scope(user_id, tc, alias="g")

    conn = _conn()
    cur = conn.cursor()
    cutoff = window_cutoff_ts(days)
    cur.execute(
        f"""
        WITH ranked_blunders AS (
            SELECT g.url, date(g.end_time, 'unixepoch', '+3 hours') AS day, b.move_num,
                LAG(b.move_num) OVER (PARTITION BY g.url ORDER BY b.move_num) as prev_move
            FROM blunders b
            JOIN games g ON g.user_id = b.user_id AND g.url = b.game_url
            WHERE {clause_g} AND g.end_time >= ?
              AND b.is_my_blunder=1 AND b.is_berserk=0 AND b.is_instant=0
        )
        SELECT day, COUNT(DISTINCT url) as cascade_games
        FROM ranked_blunders
        WHERE move_num - prev_move <= 5
        GROUP BY day ORDER BY day ASC
        """,
        (*scope_params_g, cutoff),
    )
    rows = cur.fetchall()
    conn.close()
    return [{"Дата": day, "Каскады": cnt} for day, cnt in rows]


def get_blunder_map_data(
    user_id: int = OWNER_USER_ID,
    time_class: str = DEFAULT_TIME_CLASS,
):
    """Тепловая карта зевков по ходам (для 13_Blunder_Map.py)."""
    tc = validate_time_class(time_class)
    clause_g, scope_params_g = _scope(user_id, tc, alias="g")

    conn = _conn()
    cur = conn.cursor()
    cur.execute(
        f"""
        SELECT b.move_num, COUNT(*), AVG(b.loss_cp), AVG(b.time_spent)
        FROM blunders b
        JOIN games g ON g.user_id = b.user_id AND g.url = b.game_url
        WHERE {clause_g} AND b.is_my_blunder=1 AND b.is_berserk=0 AND b.is_instant=0
          AND b.move_num BETWEEN 11 AND 30
        GROUP BY b.move_num ORDER BY b.move_num
        """,
        scope_params_g,
    )
    rows = cur.fetchall()
    conn.close()
    return [
        {
            "Ход": move,
            "Зевки": cnt,
            "Потеря (CP)": round(loss or 0),
            "Время (сек)": round(t or 0, 2),
        }
        for move, cnt, loss, t in rows
    ]