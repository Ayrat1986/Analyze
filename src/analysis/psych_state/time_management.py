# File: src/analysis/psych_state/time_management.py
# Repo: Ayrat1986/Analyze
# Version: v29.0
# Date: 2026-12-24
# Изменения v29.0:
#  - Мультипользовательские фильтры: report_time_profile / report_clock_checkpoints /
#    report_lag_report / run_time_management принимают user_id, time_class.
#  - Joins blunders↔games по составному FK (g.url = b.game_url AND g.user_id = b.user_id).
#  - player берётся через get_player_for_user(user_id).
# ============================================================
import json
import statistics
from datetime import datetime, timedelta, timezone

import _common
from _chess_utils import parse_time_spent
from analysis.common import report_context
from core.time_control import is_primary
from .common import (
    _conn,
    _is_player_white,
    _load_clocks_evals,
    get_player_for_user,
    get_scope,
    OWNER_USER_ID,
    DEFAULT_TIME_CLASS,
    validate_time_class,
)

DB_FILE = str(_common.BASE_DIR / "data" / "chess.db")


def report_clock_checkpoints(
    conn,
    w,
    days=90,
    user_id: int = OWNER_USER_ID,
    time_class: str = DEFAULT_TIME_CLASS,
):
    """
    Выводит медианное время игрока, соперника и дельту
    на 10, 20, 30, 40, 50, 60 ходах (для контроля 1+0).
    """
    tc = validate_time_class(time_class)
    player = get_player_for_user(user_id)
    clause, scope_params = get_scope(user_id, tc)

    cutoff = int((datetime.now(timezone.utc) - timedelta(days=days)).timestamp())
    cur = conn.cursor()
    cur.execute(
        f"""
        SELECT white, clocks, time_control FROM games
        WHERE {clause} AND end_time >= ?
          AND clocks IS NOT NULL AND clocks != '[]'
        """,
        (*scope_params, cutoff),
    )

    checkpoints = [10, 20, 30, 40, 50, 60]
    data = {cp: {"my": [], "opp": [], "delta": []} for cp in checkpoints}

    for white, clocks_raw, tc_row in cur.fetchall():
        if not is_primary(tc_row):
            continue
        try:
            clocks = json.loads(clocks_raw)
        except Exception:
            continue

        is_white = _is_player_white(white, player)

        for cp in checkpoints:
            idx_white = (cp * 2) - 2
            idx_black = (cp * 2) - 1

            if len(clocks) > max(idx_white, idx_black):
                my_time = clocks[idx_white] if is_white else clocks[idx_black]
                opp_time = clocks[idx_black] if is_white else clocks[idx_white]

                if my_time is not None and opp_time is not None:
                    data[cp]["my"].append(my_time)
                    data[cp]["opp"].append(opp_time)
                    data[cp]["delta"].append(my_time - opp_time)

    w.w_separator(title="⏱️ ВРЕМЯ ПО КОНТРОЛЬНЫМ ТОЧКАМ (Медиана, 1+0)")
    w.w(f"Игрок: {player or '—'} | user_id={user_id} | time_class={tc}")
    w.w(f"  {'Ход':<6} {'Мое время':<12} {'Время сопер.':<12} {'Дельта':<10} {'N партий'}")
    w.w("  " + "-" * 55)

    for cp in checkpoints:
        my_vals = data[cp]["my"]
        if not my_vals:
            w.w(f"  {cp:<6} —            —            —          N=0")
            continue

        med_my = statistics.median(my_vals)
        med_opp = statistics.median(data[cp]["opp"])
        med_delta = statistics.median(data[cp]["delta"])

        w.w(f"  {cp:<6} {med_my:>6.1f} сек     {med_opp:>6.1f} сек     {med_delta:>+6.1f} сек   N={len(my_vals)}")

    w.w()
    w.w("  💡 Зеленая зона: к 20-му ходу >40 сек, к 30-му >30 сек.")
    w.w()


def report_time_profile(
    conn,
    w,
    days=90,
    user_id: int = OWNER_USER_ID,
    time_class: str = DEFAULT_TIME_CLASS,
):
    """Профиль времени и просрочек."""
    tc = validate_time_class(time_class)
    clause, scope_params = get_scope(user_id, tc)
    clause_g, scope_params_g = get_scope(user_id, tc, alias="g")

    cur = conn.cursor()
    w.w_separator(title="TIME PROFILE: просрочки, менеджмент, тайминг")
    w.w(f"user_id={user_id} | time_class={tc}")
    w.w("📊 СЕКЦИЯ 1: ПРОСРОЧКИ")
    cur.execute(
        f"""
        SELECT timeout_at_move, COUNT(*), ROUND(AVG(timeout_with_clock), 1)
        FROM games
        WHERE {clause} AND timeout_at_move IS NOT NULL AND reason = 'просрочка'
        GROUP BY timeout_at_move ORDER BY timeout_at_move
        """,
        scope_params,
    )
    rows = cur.fetchall()
    if rows:
        total = sum(r[1] for r in rows)
        w.w(f"  Всего просрочек: {total}")
        w.w(f"  {'Ход':<6} {'Просрочек':<12} {'Ср. остаток (сек)'}")
        w.w("  " + "-" * 40)
        for move, cnt, avg_rem in sorted(rows, key=lambda x: -x[1])[:10]:
            w.w(f"  {move:<6} {cnt:<12} {avg_rem or 0:.1f}")
    else:
        w.w("  ⚠️ Нет данных о просрочках.")
    w.w()

    w.w("📊 СЕКЦИЯ 2: ТАЙМИНГ ЗЕВКОВ")
    cur.execute(
        f"""
        SELECT b.move_num,
               COUNT(*),
               ROUND(AVG(MIN(b.loss_cp, 1000))),
               ROUND(AVG(b.time_spent), 1)
        FROM blunders b JOIN games g ON g.url = b.game_url AND g.user_id = b.user_id
        WHERE {clause_g}
          AND b.is_berserk=0 AND b.is_instant=0 AND b.is_my_blunder=1
          AND b.time_spent IS NOT NULL
          AND (b.move_uci IS NULL OR b.best_move_uci IS NULL OR b.move_uci != b.best_move_uci)
        GROUP BY b.move_num HAVING COUNT(*) >= 2 ORDER BY COUNT(*) DESC LIMIT 15
        """,
        scope_params_g,
    )
    blunder_rows = cur.fetchall()
    if blunder_rows:
        w.w(f"  {'Ход':<6} {'Зевков':<8} {'Ср.потеря':<12} {'Ср.время'}")
        w.w("  " + "-" * 42)
        for mn, cnt, avg_loss, avg_time in blunder_rows:
            w.w(f"  {mn:<6} {cnt:<8} {avg_loss or 0:<12.0f} {avg_time or 0:.1f} сек")
    else:
        w.w("  ⚠️ Недостаточно данных по таймингу зевков.")


def report_lag_report(
    conn,
    w,
    user_id: int = OWNER_USER_ID,
    time_class: str = DEFAULT_TIME_CLASS,
):
    tc = validate_time_class(time_class)
    player = get_player_for_user(user_id)
    clause, scope_params = get_scope(user_id, tc)

    cur = conn.cursor()
    cur.execute(
        f"""
        SELECT url, white, won, draw, is_lag, clocks
        FROM games
        WHERE is_cheater=0 AND clocks IS NOT NULL AND clocks != '[]' AND {clause}
        """,
        scope_params,
    )
    rows = cur.fetchall()

    lag_games = 0
    clean_games = 0
    lag_score = 0.0
    clean_score = 0.0
    total_games = 0
    total_anomalies = 0

    lost_per_move = []
    lost_per_game = []

    for url, white, won, draw, is_lag, clocks_raw in rows:
        clocks, _ = _load_clocks_evals(clocks_raw, None)
        if not clocks:
            continue
        player_is_white = _is_player_white(white, player)
        times = parse_time_spent(clocks, player_is_white)
        if len(times) < 5:
            continue

        total_games += 1
        score = 1.0 if won == 1 else (0.5 if draw == 1 else 0.0)
        median_time = statistics.median(times)
        anomalies = [t for t in times if t > max(5.0, median_time * 3)]

        if anomalies or is_lag == 1:
            lag_games += 1
            lag_score += score
        else:
            clean_games += 1
            clean_score += score

        if anomalies:
            total_anomalies += len(anomalies)
            move_losses = [max(0.0, t - median_time) for t in anomalies]
            lost_per_move.extend(move_losses)
            lost_per_game.append(sum(move_losses))

    w.w_separator(title="LAG REPORT — аномалии времени и потери секунд")
    w.w(f"Игрок: {player or '—'} | user_id={user_id} | time_class={tc}")
    w.w(f"Всего партий с часами:    {total_games}")
    w.w(f"Партий с лагом:           {lag_games} ({lag_games / max(1, total_games) * 100:.1f}%)")
    w.w(f"Win% без лагов:           {clean_score / max(1, clean_games) * 100:.1f}% (N={clean_games})")
    w.w(f"Win% с лагами:            {lag_score / max(1, lag_games) * 100:.1f}% (N={lag_games})")
    w.w(f"Аномальных ходов:         {total_anomalies}")

    if lost_per_game:
        w.w(
            f"Потеряно за партию (лаг): мин {min(lost_per_game):.1f} сек | "
            f"мед {statistics.median(lost_per_game):.1f} сек | "
            f"макс {max(lost_per_game):.1f} сек"
        )
    if lost_per_move:
        w.w(
            f"Потеряно за 1 скачок:     мин {min(lost_per_move):.1f} сек | "
            f"ср {statistics.mean(lost_per_move):.1f} сек | "
            f"макс {max(lost_per_move):.1f} сек"
        )


def run_time_management(
    user_id: int = OWNER_USER_ID,
    time_class: str = DEFAULT_TIME_CLASS,
):
    """Оркестратор отчетов по времени."""
    tc = validate_time_class(time_class)
    conn = _conn()
    try:
        with report_context("time_profile") as w:
            report_time_profile(conn, w, user_id=user_id, time_class=tc)
            report_clock_checkpoints(conn, w, user_id=user_id, time_class=tc)
        with report_context("lag_report") as w:
            report_lag_report(conn, w, user_id=user_id, time_class=tc)
    finally:
        conn.close()


if __name__ == "__main__":
    run_time_management()