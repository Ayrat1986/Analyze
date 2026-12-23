# File: src/analysis/dashboard_dynamics.py
# Repo: Ayrat1986/Analyze
# Version: v27.7
# Date: 2026-12-23
# Изменения v27.7:
#  - Все запросы к games фильтруются через scope_where(user_id, time_class).
#  - По умолчанию: user_id=1 (OWNER_USER_ID), time_class='bullet' (§16: 1+0 не смешивается с 3+2).
#  - Безопасная обёртка для calc_window_factors / game_aggr_scores:
#    если они уже принимают user_id/time_class — передаёт; иначе fallback (без падения).
# ============================================================
import json
import statistics
import inspect
from datetime import datetime
from _chess_utils import parse_time_spent
from analysis.common import (
    PLAYER,
    WINDOW_LABELS,
    WINDOWS,
    window_cutoff_ts,
    window_label,
)
from analysis.dashboard_db import game_aggr_scores, get_conn, percentile
from analysis.dashboard_kpis import calc_window_factors
from core.метрики import game_rating
from core.user_scope import (
    OWNER_USER_ID,
    DEFAULT_TIME_CLASS,
    scope_where,
    validate_time_class,
)


def _calc_window_factors_filtered(cur, cutoff, user_id, time_class):
    """Передаёт user_id/time_class, если calc_window_factors их поддерживает; иначе fallback."""
    try:
        sig = inspect.signature(calc_window_factors)
        params = sig.parameters
        kwargs = {}
        if "user_id" in params:
            kwargs["user_id"] = user_id
        if "time_class" in params:
            kwargs["time_class"] = time_class
        if kwargs:
            return calc_window_factors(cur, cutoff, **kwargs)
    except (TypeError, ValueError):
        pass
    return calc_window_factors(cur, cutoff)


def _game_aggr_scores_filtered(cur, cutoff, user_id, time_class):
    """Передаёт user_id/time_class, если game_aggr_scores их поддерживает; иначе fallback."""
    try:
        sig = inspect.signature(game_aggr_scores)
        params = sig.parameters
        kwargs = {}
        if "user_id" in params:
            kwargs["user_id"] = user_id
        if "time_class" in params:
            kwargs["time_class"] = time_class
        if kwargs:
            return game_aggr_scores(cur, cutoff, **kwargs)
    except (TypeError, ValueError):
        pass
    return game_aggr_scores(cur, cutoff)


def last_session_vs_windows(
    user_id: int = OWNER_USER_ID,
    time_class: str = DEFAULT_TIME_CLASS,
) -> list:
    """Сравнение последней игровой сессии (разрыв <= 30 мин) с окнами 2/7/30/90/365 дней."""
    tc = validate_time_class(time_class)
    clause, scope_params = scope_where(user_id, tc)

    conn = get_conn()
    cur = conn.cursor()
    rows = []
    try:
        cur.execute(
            f"""
            SELECT end_time, won, draw, acpl, my_rating
            FROM games
            WHERE is_lag=0 AND is_cheater=0 AND end_time > 0 AND {clause}
            ORDER BY end_time DESC
            LIMIT 100
            """,
            tuple(scope_params),
        )
        recent = cur.fetchall()
        session_games = []
        prev_ts = None
        for end_ts, won, draw, acpl, my_r in recent:
            if prev_ts is not None and (prev_ts - end_ts) > 1800:
                break
            session_games.append((won or 0, draw or 0, acpl or 0.0, my_r or 0))
            prev_ts = end_ts

        if session_games:
            n = len(session_games)
            wins = sum(g[0] for g in session_games)
            draws = sum(g[1] for g in session_games)
            acpls = [g[2] for g in session_games if g[2] > 0]
            ratings = [g[3] for g in session_games if g[3] > 0]
            avg_acpl = statistics.mean(acpls) if acpls else 0.0
            acpls_sorted = sorted(acpls)
            rows.append({
                "label": "Последняя сессия",
                "games": n,
                "win_rate": f"{(wins + 0.5 * draws) / n * 100:.1f}%",
                "acpl": round(avg_acpl, 1),
                "gamr": round(game_rating(avg_acpl)),
                "my_rating": round(statistics.mean(ratings)) if ratings else 0,
                "p90": round(percentile(acpls_sorted, 0.90)) if acpls_sorted else 0,
            })
        else:
            rows.append({
                "label": "Последняя сессия",
                "games": 0,
                "win_rate": "—",
                "acpl": 0,
                "gamr": 0,
                "my_rating": 0,
                "p90": 0,
            })

        for days in (2, 7, 30, 90, 365):
            cutoff = window_cutoff_ts(days)
            cur.execute(
                f"""
                SELECT COUNT(*), SUM(won), SUM(draw), AVG(acpl), AVG(my_rating)
                FROM games
                WHERE is_lag=0 AND is_cheater=0 AND end_time >= ? AND {clause}
                """,
                (cutoff, *scope_params),
            )
            n, wins, draws, avg_acpl, avg_my = cur.fetchone()
            n = n or 0
            if not n:
                rows.append({
                    "label": window_label(days),
                    "games": 0,
                    "win_rate": "—",
                    "acpl": 0,
                    "gamr": 0,
                    "my_rating": 0,
                    "p90": 0,
                })
                continue

            cur.execute(
                f"""
                SELECT acpl FROM games
                WHERE is_lag=0 AND is_cheater=0 AND end_time >= ? AND acpl > 0 AND {clause}
                ORDER BY acpl ASC
                """,
                (cutoff, *scope_params),
            )
            acpls_sorted = [float(r[0]) for r in cur.fetchall() if r[0] is not None]
            wins, draws = wins or 0, draws or 0
            avg_acpl = avg_acpl or 0.0
            rows.append({
                "label": window_label(days),
                "games": n,
                "win_rate": f"{(wins + 0.5 * draws) / n * 100:.1f}%",
                "acpl": round(avg_acpl, 1),
                "gamr": round(game_rating(avg_acpl)),
                "my_rating": round(avg_my) if avg_my else 0,
                "p90": round(percentile(acpls_sorted, 0.90)) if acpls_sorted else 0,
            })
    finally:
        try:
            conn.close()
        except Exception:
            pass

    return rows


def full_dynamics(
    user_id: int = OWNER_USER_ID,
    time_class: str = DEFAULT_TIME_CLASS,
) -> list:
    """Полная динамика по окнам WINDOWS с 4 контурами (GameR, SpeedR, AggrR, StateR) и CombR."""
    tc = validate_time_class(time_class)
    conn = get_conn()
    cur = conn.cursor()
    result = []
    try:
        for days in WINDOWS:
            cutoff = window_cutoff_ts(days)
            m = _calc_window_factors_filtered(cur, cutoff, user_id, tc)
            n = m["games"]
            if not n:
                continue

            home = round(m["avg_my"]) if m["avg_my"] else 0
            g_r = round(m["gamr"])
            s_r = round(m["speedr"])
            a_r = round(m["aggr_r"])
            st_r = round(m["state_r"])
            c_r = round(m["combr"])
            score = (m["wins"] + 0.5 * m["draws"]) / n

            result.append({
                "window": WINDOW_LABELS[days],
                "games": n,
                "peak": m["peak"],
                "home": home,
                "bottom": m["bottom"],
                "win_rate": round(score * 100, 1),
                "avg_opp": round(m["avg_opp"]) if m["avg_opp"] else 0,
                "gamr": g_r,
                "speedr": s_r,
                "aggr_r": a_r,
                "state_r": st_r,
                "combined_r": c_r,
                "delta": (c_r - home) if home else 0,
                "delta_gs": g_r - s_r,
                "delta_as": a_r - st_r,
                "avg_time": round(m["avg_t"], 2),
                "perf": round(m["perf"]),
                "p10": round(m["p10"]),
                "p50": round(m["p50"]),
                "p90": round(m["p90"]),
                "acpl": round(m["acpl"], 1),
            })
    finally:
        try:
            conn.close()
        except Exception:
            pass

    return result


def monitoring_snapshot(
    user_id: int = OWNER_USER_ID,
    time_class: str = DEFAULT_TIME_CLASS,
) -> list:
    """Снапшоты динамики по окнам 1 / 7 / 30 / 90 дней для 00_INDEX.txt."""
    tc = validate_time_class(time_class)
    conn = get_conn()
    cur = conn.cursor()
    snapshots = []
    today_str = datetime.now().strftime("%Y-%m-%d")
    windows_spec = [(1, "Сегодня"), (7, "7 дней"), (30, "30 дней"), (90, "90 дней")]

    try:
        for days, label in windows_spec:
            cutoff = window_cutoff_ts(days)
            m = _calc_window_factors_filtered(cur, cutoff, user_id, tc)
            if not m["games"]:
                continue

            c_r = round(m["combr"])
            home = round(m["avg_my"]) if m["avg_my"] else 0
            aggr_scores = _game_aggr_scores_filtered(cur, cutoff, user_id, tc)
            hunter_pct = (
                sum(1 for a in aggr_scores if a > 8.0) / len(aggr_scores) * 100.0
                if aggr_scores else 0.0
            )

            snapshots.append({
                "window": label,
                "date": today_str,
                "combined_r": c_r,
                "delta": (c_r - home) if home else 0,
                "stddev_acpl": round(m["std_acpl"], 1),
                "aggression": round(m["aggr_score"], 1),
                "hunter_pct": round(hunter_pct),
            })
    finally:
        try:
            conn.close()
        except Exception:
            pass

    return snapshots


def time_vs_rating(
    user_id: int = OWNER_USER_ID,
    time_class: str = DEFAULT_TIME_CLASS,
) -> list:
    """Группировка партий за 90 дней по темпу (AvgT) против GameR и Win%."""
    tc = validate_time_class(time_class)
    clause, scope_params = scope_where(user_id, tc)

    conn = get_conn()
    cur = conn.cursor()
    cutoff = window_cutoff_ts(90)
    buckets = {
        "< 0.8с": [],
        "0.8-1.1с": [],
        "1.1-1.4с": [],
        "> 1.4с": [],
    }
    try:
        cur.execute(
            f"""
            SELECT clocks, white, acpl, won, draw FROM games
            WHERE is_lag=0 AND is_cheater=0 AND end_time >= ? AND clocks IS NOT NULL AND {clause}
            """,
            (cutoff, *scope_params),
        )
        for c_raw, w, acpl, won, draw in cur.fetchall():
            try:
                c = json.loads(c_raw)
                t = parse_time_spent(c, w == PLAYER)
                if not t:
                    continue
                avg_t = statistics.mean(t)
                if avg_t < 0.8:
                    key = "< 0.8с"
                elif avg_t < 1.1:
                    key = "0.8-1.1с"
                elif avg_t < 1.4:
                    key = "1.1-1.4с"
                else:
                    key = "> 1.4с"
                buckets[key].append((acpl or 0.0, (won or 0) + 0.5 * (draw or 0)))
            except Exception:
                pass
    finally:
        try:
            conn.close()
        except Exception:
            pass

    out = []
    for label, items in buckets.items():
        if not items:
            continue
        valid_acpl = [x[0] for x in items if x[0] > 0]
        avg_a = statistics.mean(valid_acpl) if valid_acpl else 0.0
        win_p = sum(x[1] for x in items) / len(items) * 100.0
        out.append({
            "bucket": label,
            "games": len(items),
            "win_rate": round(win_p, 1),
            "acpl": round(avg_a, 1),
            "gamr": round(game_rating(avg_a)),
        })
    return out


def combined_vs_perf(
    user_id: int = OWNER_USER_ID,
    time_class: str = DEFAULT_TIME_CLASS,
) -> list:
    """Сравнение расчётного 4-факторного CombR и фактического Perf по окнам."""
    return [
        {
            "window": d["window"],
            "combined_r": d["combined_r"],
            "perf": d["perf"],
            "gap": d["perf"] - d["combined_r"],
        }
        for d in full_dynamics(user_id=user_id, time_class=time_class)
    ]