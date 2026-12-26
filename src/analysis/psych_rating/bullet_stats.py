# File: src/analysis/psych_rating/bullet_stats.py
# Repo: Ayrat1986/Analyze
# Version: v29.0
# Date: 2026-12-24
# Изменения v29.0:
#  - Мультипользовательский режим: читаем партии из таблицы games с фильтром
#    (user_id, time_class), а не из chess_api_cache.json (раньше это был
#    единственный путь через fetch_api.get_games_from_cache → всегда владелец).
#  - report_bullet_stats(user_id, time_class).
#  - get_peak_for_interval и calculate_stats переведены на поля БД
#    (my_rating, opp_rating, won, draw, end_time, acpl).
#  - Формулы perf_rating/anchor — из core.метрики (§17).
# ============================================================
import os
import statistics
from datetime import datetime, timezone, timedelta

from core.метрики import perf_rating, anchor
from analysis.common import REPORTS_DIR
from .common import (
    _conn,
    get_scope,
    get_player_for_user,
    OWNER_USER_ID,
    DEFAULT_TIME_CLASS,
    validate_time_class,
)


def _load_games(
    conn,
    user_id: int,
    time_class: str,
    days: int,
) -> list[dict]:
    """Все партии пользователя за окно days (включая acpl>0 и acpl=0)."""
    clause, scope_params = get_scope(user_id, time_class)
    cutoff_ts = int((datetime.now(timezone.utc) - timedelta(days=days)).timestamp())

    cur = conn.cursor()
    cur.execute(
        f"""
        SELECT url, end_time, white, black, my_rating, opp_rating, won, draw, acpl, reason
        FROM games
        WHERE {clause} AND end_time >= ?
        ORDER BY end_time ASC
        """,
        (*scope_params, cutoff_ts),
    )
    rows = cur.fetchall()
    out = []
    for (url, end_time, white, black, my_rating, opp_rating, won, draw, acpl, reason) in rows:
        out.append({
            "url": url,
            "end_time": end_time or 0,
            "white": white or "",
            "black": black or "",
            "my_rating": my_rating or 0,
            "opp_rating": opp_rating or 0,
            "won": int(won or 0),
            "draw": int(draw or 0),
            "acpl": acpl or 0,
            "reason": reason or "",
        })
    return out


def _peak_and_avg_opp_in_window(
    conn,
    user_id: int,
    time_class: str,
    days_ago_min: int,
    days_ago_max: int,
) -> tuple[int, float]:
    """
    Максимальный my_rating и средний opp_rating за интервал
    (days_ago_max .. days_ago_min) — используется для якоря.
    """
    clause, scope_params = get_scope(user_id, time_class)
    now = datetime.now(timezone.utc)
    cutoff_newest = int((now - timedelta(days=days_ago_min)).timestamp())
    cutoff_oldest = int((now - timedelta(days=days_ago_max)).timestamp())

    cur = conn.cursor()
    cur.execute(
        f"""
        SELECT MAX(my_rating), AVG(CASE WHEN opp_rating > 0 THEN opp_rating END)
        FROM games
        WHERE {clause}
          AND end_time > ? AND end_time <= ?
        """,
        (*scope_params, cutoff_oldest, cutoff_newest),
    )
    row = cur.fetchone()
    peak = int(row[0]) if row and row[0] else 0
    avg_opp = float(row[1]) if row and row[1] else 0.0
    return peak, avg_opp


def calculate_stats(
    games: list[dict],
    player: str,
    peak_for_anchor: int,
    avg_opp_for_anchor: float | None = None,
) -> dict | None:
    """Статистика по списку партий пользователя (из БД)."""
    total = len(games)
    if total == 0:
        return None

    wins = losses = draws = 0
    ratings = []
    win_ratings = []
    loss_ratings = []
    my_ratings_with_time = []

    player_low = (player or "").lower()

    for g in games:
        white = (g.get("white") or "").strip().lower()
        is_white = white == player_low
        my_rating = g.get("my_rating") or 0
        opp_rating = g.get("opp_rating") or 0
        won = int(g.get("won") or 0)
        draw = int(g.get("draw") or 0)

        if my_rating > 0:
            my_ratings_with_time.append((g.get("end_time", 0), my_rating))
        if opp_rating > 0:
            ratings.append(opp_rating)

        if won:
            wins += 1
            if opp_rating > 0:
                win_ratings.append(opp_rating)
        elif draw:
            draws += 1
        else:
            losses += 1
            if opp_rating > 0:
                loss_ratings.append(opp_rating)

    actual_avg_opp = sum(ratings) / len(ratings) if ratings else 0.0

    my_sorted = sorted(my_ratings_with_time, key=lambda x: x[0])
    my_vals = [r for _, r in my_sorted]
    avg_my = sum(my_vals) / len(my_vals) if my_vals else 0.0
    first_my = my_sorted[0][1] if my_sorted else 0
    last_my = my_sorted[-1][1] if my_sorted else 0
    gap = avg_my - actual_avg_opp if (avg_my and actual_avg_opp) else 0.0

    min_window = min(my_vals) if my_vals else 0
    perf = perf_rating(actual_avg_opp, wins, draws, total)
    anchor_final = anchor(min_window, peak_for_anchor, actual_avg_opp)

    return {
        "total": total,
        "wins": wins,
        "losses": losses,
        "draws": draws,
        "win_rate": (wins / total) * 100,
        "loss_rate": (losses / total) * 100,
        "draw_rate": (draws / total) * 100,
        "avg_opp": actual_avg_opp,
        "avg_win": sum(win_ratings) / len(win_ratings) if win_ratings else 0,
        "avg_loss": sum(loss_ratings) / len(loss_ratings) if loss_ratings else 0,
        "max_rating": max(my_vals) if my_vals else 0,
        "perf_rating": perf,
        "avg_my_rating": avg_my,
        "first_my_rating": first_my,
        "last_my_rating": last_my,
        "gap": gap,
        "anchor_min": min_window,
        "anchor_peak": peak_for_anchor - 150 if peak_for_anchor else 0,
        "anchor_formula": actual_avg_opp * 0.98 if actual_avg_opp > 0 else 0,
        "anchor_final": anchor_final,
        "peak_in_window": peak_for_anchor,
    }


def _print_block(title: str, stats: dict | None, f):
    f.write("=" * 50 + "\n")
    f.write(f" ОКНО: {title}\n")
    f.write("=" * 50 + "\n")
    if not stats:
        f.write(" Нет данных.\n\n")
        return
    f.write(f" Партий: {stats['total']}\n")
    f.write(f" Победы: {stats['wins']} ({stats['win_rate']:.1f}%)\n")
    f.write(f" Поражения: {stats['losses']} ({stats['loss_rate']:.1f}%)\n")
    f.write(f" Ничьи: {stats['draws']} ({stats['draw_rate']:.1f}%)\n")
    f.write("-" * 50 + "\n")
    f.write(f" Исторический пик до окна: {stats['peak_in_window']}\n")
    f.write(f" Мой рейтинг на начало: {stats['first_my_rating']}\n")
    f.write(f" Мой средний рейтинг: {stats['avg_my_rating']:.0f}\n")
    f.write(f" Мой последний рейтинг: {stats['last_my_rating']}\n")
    f.write(f" Средний рейтинг соперников: {stats['avg_opp']:.0f}\n")
    f.write(f"  - В победах: {stats['avg_win']:.0f}\n")
    f.write(f"  - В поражениях: {stats['avg_loss']:.0f}\n")
    f.write(f" Разрыв: {stats['gap']:+.0f}\n")
    f.write("-" * 50 + "\n")
    f.write(f" 🔥 PERFORMANCE: {stats['perf_rating']:.0f}\n")
    f.write("-" * 50 + "\n")
    f.write(f" ⚓ ЯКОРЬ:\n")
    f.write(f"  1) Минимум: {stats['anchor_min']}\n")
    f.write(f"  2) Пик − 150: {stats['anchor_peak']}\n")
    f.write(f"  3) Ср. рейтинг ×0.98: {stats['anchor_formula']:.0f}\n")
    f.write(f"  ⚓ ИТОГОВЫЙ: {stats['anchor_final']:.0f}\n\n")


def report_bullet_stats(
    user_id: int = OWNER_USER_ID,
    time_class: str = DEFAULT_TIME_CLASS,
):
    """
    Статистика по окнам 1/2/7/30/90 дней (из БД, с фильтром user_id/time_class).
    В отличие от старой версии — не зависит от наличия chess_api_cache.json
    и одинаково работает для любого пользователя и контроля.
    """
    tc = validate_time_class(time_class)
    player = get_player_for_user(user_id)
    if not player:
        print(f"⚠️ bullet_stats пропущен: для user_id={user_id} не найден username.")
        return

    conn = _conn()
    try:
        all_games = _load_games(conn, user_id, tc, days=90)
        if not all_games:
            print(f"⚠️ bullet_stats пропущен: нет партий в БД (user_id={user_id}, tc={tc}).")
            return

        # Пики и средний рейтинг соперников по интервалам
        peaks = {
            1: _peak_and_avg_opp_in_window(conn, user_id, tc, 0, 90),
            2: _peak_and_avg_opp_in_window(conn, user_id, tc, 1, 90),
            7: _peak_and_avg_opp_in_window(conn, user_id, tc, 2, 90),
            30: _peak_and_avg_opp_in_window(conn, user_id, tc, 7, 90),
            90: _peak_and_avg_opp_in_window(conn, user_id, tc, 30, 90),
        }

        now = datetime.now(timezone.utc)
        path = os.path.join(REPORTS_DIR, "bullet_stats_report.txt")

        with open(path, "w", encoding="utf-8") as f:
            f.write("=" * 50 + "\n СТАТИСТИКА BULLET\n" + "=" * 50 + "\n")
            f.write(f"user_id={user_id} | time_class={tc} | player={player}\n")
            f.write("=" * 50 + "\n\n")

            for d in [1, 2, 7, 30, 90]:
                title = f"{d} ДЕНЬ" if d == 1 else (f"{d} ДНЯ" if d == 2 else f"{d} ДНЕЙ")
                cutoff_utc = int((now - timedelta(days=d)).timestamp())
                games_in_window = [g for g in all_games if g.get("end_time", 0) >= cutoff_utc]
                peak_for_anchor, avg_opp_for_anchor = peaks[d]
                stats = calculate_stats(games_in_window, player, peak_for_anchor, avg_opp_for_anchor)
                _print_block(title, stats, f)

            f.write("✅ Готово.\n")

        print(f"\n✅ {path}")
    finally:
        conn.close()