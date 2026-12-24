# File: src/analysis/psych_rating/monitoring.py
# Repo: Ayrat1986/Analyze
# Version: v29.0
# Date: 2026-12-24
# Изменения v29.0:
#  - Мультипользовательский monitoring_log: PK (user_id, date), авто-пересборка старой таблицы.
#  - Фильтрация по user_id и time_class.
#  - 4-факторный CombR через core.метрики (GameR/SpeedR/AggrR/StateR), §17.
#  - Δ = CombR - Дом (средний рейтинг), §CODEX; ΔGS можно посмотреть в коде.
#  - save_daily_snapshot/backfill умеют проходить по всем активным пользователям/контролям.
# ============================================================
import argparse
import json
import sqlite3
import statistics
import time
from datetime import datetime, timezone, timedelta

import _common
from core.метрики import (
    STOCKFISH_BASE,
    SPEED_PENALTY_K,
    game_rating,
    speed_rating,
    aggression_rating,
    state_rating,
    combined_rating,
    _load_coefs,
    CONV_BASELINE,
    CASCADE_BASELINE,
)
from core.time_control import parse_time_control_strict, is_primary, PRIMARY_BASE_SEC

DB_FILE = str(_common.BASE_DIR / "data" / "chess.db")
PLAYER = _common.CONFIG.get("player", "")

OWNER_USER_ID = _common.OWNER_USER_ID
DEFAULT_TIME_CLASS = _common.DEFAULT_TIME_CLASS

MONITORING_SCHEMA = """
CREATE TABLE IF NOT EXISTS monitoring_log (
    user_id INTEGER NOT NULL DEFAULT 1,
    date TEXT NOT NULL,
    games INTEGER,
    avg_my_rating REAL,
    avg_opp_rating REAL,
    perf_rating REAL,
    acpl REAL,
    game_r REAL,
    speed_r REAL,
    combined_r REAL,
    delta REAL,
    stddev_acpl REAL,
    aggression REAL,
    hunter_pct REAL,
    notes TEXT,
    PRIMARY KEY (user_id, date)
);
"""


def _conn():
    return sqlite3.connect(DB_FILE)


def _table_exists(conn, table: str) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone())


def _table_cols(conn, table: str) -> set:
    if not _table_exists(conn, table):
        return set()
    return {str(r[1]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def _ensure_monitoring_schema(conn) -> None:
    """Гарантирует multi-user схему monitoring_log с PK (user_id, date)."""
    if not _table_exists(conn, "monitoring_log"):
        conn.executescript(MONITORING_SCHEMA)
        conn.commit()
        return

    cols = _table_cols(conn, "monitoring_log")
    if "user_id" not in cols:
        conn.execute("ALTER TABLE monitoring_log ADD COLUMN user_id INTEGER NOT NULL DEFAULT 1")
        conn.commit()
        cols.add("user_id")

    info = conn.execute("PRAGMA table_info(monitoring_log)").fetchall()
    pk_cols = [str(r[1]) for r in sorted(info, key=lambda x: x[5]) if int(r[5]) > 0]
    if pk_cols == ["date"]:
        # Старая глобальная таблица: date PRIMARY KEY. Пересобираем под (user_id, date).
        conn.execute("DROP TABLE IF EXISTS _monitoring_log_old")
        conn.execute("ALTER TABLE monitoring_log RENAME TO _monitoring_log_old")
        conn.executescript(MONITORING_SCHEMA)
        old_cols = _table_cols(conn, "_monitoring_log_old")
        common = [c for c in (
            "user_id", "date", "games", "avg_my_rating", "avg_opp_rating", "perf_rating",
            "acpl", "game_r", "speed_r", "combined_r", "delta", "stddev_acpl",
            "aggression", "hunter_pct", "notes"
        ) if c in old_cols]
        if common:
            sel_user = "COALESCE(user_id, 1)" if "user_id" in old_cols else "1"
            select_cols = [sel_user if c == "user_id" else c for c in common]
            conn.execute(
                f"INSERT INTO monitoring_log ({', '.join(common)}) "
                f"SELECT {', '.join(select_cols)} FROM _monitoring_log_old"
            )
        conn.execute("DROP TABLE _monitoring_log_old")
        conn.commit()
        return

    # Если PK не (user_id, date), но колонки есть — пробуем уникальный индекс
    if pk_cols != ["user_id", "date"]:
        try:
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS ux_monitoring_user_date "
                "ON monitoring_log(user_id, date)"
            )
            conn.commit()
        except sqlite3.Error:
            pass


def _get_username(conn, user_id: int) -> str:
    return _common.get_user_username(user_id) or PLAYER


def _normalized_coefs() -> dict:
    """Возвращает словарь коэффициентов с актуальной шкалой STOCKFISH_BASE / SPEED_PENALTY_K."""
    coefs = dict(_load_coefs() or {})
    coefs["speed_b"] = float(STOCKFISH_BASE)
    coefs["speed_k"] = -abs(float(SPEED_PENALTY_K))
    return coefs


def _compute_avg_time(clocks_raw, player_is_white: bool, time_control: str = "60"):
    """Среднее время на ход игрока по массиву clocks с учётом базы и инкремента."""
    try:
        clocks = json.loads(clocks_raw) if isinstance(clocks_raw, str) else (clocks_raw or [])
    except Exception:
        return None
    if not clocks:
        return None

    base_sec, inc_sec, _ = parse_time_control_strict(time_control or "")
    if base_sec is None:
        base_sec = PRIMARY_BASE_SEC
    inc = inc_sec or 0

    times = []
    start_ply = 0 if player_is_white else 1
    for ply in range(start_ply, len(clocks), 2):
        curr_clock = clocks[ply]
        if curr_clock is None:
            continue
        prev_clock = clocks[ply - 2] if ply >= 2 else base_sec
        if prev_clock is None:
            continue
        t = prev_clock - curr_clock + inc
        if 0 <= t < 30:
            times.append(t)

    return statistics.mean(times) if times else None


def _get_aggression(evals_raw):
    try:
        hist = json.loads(evals_raw) if evals_raw else []
        if not hist:
            return 0
        agg = 0
        prev = None
        for move, ev in hist:
            if prev is not None and ev - prev >= 50:
                agg += 1
            prev = ev
        return agg
    except Exception:
        return 0


def _compute_state_pcts(conn, start_ts, end_ts, user_id, time_class):
    """Возвращает (conv_pct, cascade_pct) для окна и пользователя/контроля."""
    g_cols = _table_cols(conn, "games")
    g_where = ["is_lag=0", "is_cheater=0", "end_time >= ?", "end_time < ?"]
    g_params = [start_ts, end_ts]
    if "user_id" in g_cols:
        g_where.append("user_id = ?")
        g_params.append(int(user_id))
    if "time_class" in g_cols:
        g_where.append("time_class = ?")
        g_params.append(str(time_class))

    conv_pct = CONV_BASELINE
    try:
        total_adv = conn.execute(
            f"SELECT COUNT(*) FROM games WHERE {' AND '.join(g_where)} AND max_eval_advantage >= 300",
            g_params,
        ).fetchone()[0] or 0
        if total_adv > 0:
            sliv = conn.execute(
                f"SELECT COUNT(*) FROM games WHERE {' AND '.join(g_where)} "
                f"AND max_eval_advantage >= 300 AND won=0 AND draw=0",
                g_params,
            ).fetchone()[0] or 0
            conv_pct = ((total_adv - sliv) / total_adv) * 100.0
    except Exception:
        pass

    cascade_pct = CASCADE_BASELINE
    b_cols = _table_cols(conn, "blunders")
    if b_cols and _table_exists(conn, "games"):
        join_where = list(g_where)
        # g.* filter
        g_alias_where = [w.replace("is_lag", "g.is_lag").replace("is_cheater", "g.is_cheater")
                         .replace("end_time", "g.end_time")
                         for w in g_where]
        if "user_id" in g_cols:
            g_alias_where = [w.replace("user_id", "g.user_id") if "user_id" in w else w for w in g_alias_where]
        if "time_class" in g_cols:
            g_alias_where = [w.replace("time_class", "g.time_class") if "time_class" in w else w for w in g_alias_where]
        b_user_cond = "AND b.user_id = ?" if "user_id" in b_cols else ""
        b_params = list(g_params) + ([int(user_id)] if "user_id" in b_cols else [])
        try:
            total_games_blunder = conn.execute(
                f"""
                SELECT COUNT(DISTINCT b.game_url)
                FROM blunders b JOIN games g ON g.url = b.game_url
                WHERE {' AND '.join(g_alias_where)}
                  AND b.is_my_blunder=1 AND b.is_berserk=0 {b_user_cond}
                """,
                b_params,
            ).fetchone()[0] or 0
            if total_games_blunder > 0:
                cascade_games = conn.execute(
                    f"""
                    SELECT COUNT(DISTINCT game_url) FROM (
                        SELECT b.game_url AS game_url, b.move_num AS move_num,
                               LAG(b.move_num) OVER(
                                   PARTITION BY b.game_url ORDER BY b.move_num
                               ) AS prev_move
                        FROM blunders b JOIN games g ON g.url = b.game_url
                        WHERE {' AND '.join(g_alias_where)}
                          AND b.is_my_blunder=1 AND b.is_berserk=0 {b_user_cond}
                    ) WHERE move_num - prev_move <= 5
                    """,
                    b_params,
                ).fetchone()[0] or 0
                cascade_pct = (cascade_games / total_games_blunder) * 100.0
        except Exception:
            pass

    return conv_pct, cascade_pct


def calc_metrics_for_window(
    conn,
    end_date_str,
    window_days=7,
    user_id: int = OWNER_USER_ID,
    time_class: str = DEFAULT_TIME_CLASS,
):
    """Считает метрики за окно (window_days) ДО конкретной даты (end_date_str)."""
    _ensure_monitoring_schema(conn)
    end_dt = datetime.strptime(end_date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    end_ts = int(end_dt.timestamp()) + 86400  # Конец дня
    start_ts = end_ts - (window_days * 86400)

    cur = conn.cursor()
    g_cols = _table_cols(conn, "games")
    where = ["is_lag=0", "is_cheater=0", "end_time >= ?", "end_time < ?", "acpl > 0"]
    params = [start_ts, end_ts]
    if "user_id" in g_cols:
        where.append("user_id = ?")
        params.append(int(user_id))
    if "time_class" in g_cols:
        where.append("time_class = ?")
        params.append(str(time_class))

    cur.execute(
        f"""
        SELECT my_rating, opp_rating, won, draw, acpl,
               white, clocks, eval_history, time_control
        FROM games
        WHERE {' AND '.join(where)}
        """,
        params,
    )
    rows = cur.fetchall()
    n = len(rows)
    if n == 0:
        return None

    ratings = [r[0] for r in rows if r[0] and r[0] > 0]
    opps = [r[1] for r in rows if r[1] and r[1] > 0]
    acpls = [r[4] for r in rows if r[4] and r[4] > 0]
    wins = sum(1 for r in rows if r[2])
    draws = sum(1 for r in rows if r[3])

    avg_my = statistics.mean(ratings) if ratings else 0
    avg_opp = statistics.mean(opps) if opps else 0
    avg_acpl = statistics.mean(acpls) if acpls else 0
    score = (wins + 0.5 * draws) / n

    perf = avg_opp + (score - 0.5) * 800 if avg_opp else 0
    gamr = game_rating(avg_acpl)

    username = _get_username(conn, user_id)
    all_times, aggs = [], []
    hunter_games = 0

    for r in rows:
        tc_raw = r[8]
        # Для владельца в bullet сохраняем фильтр 1+0 (is_primary), как было раньше.
        # Для остальных пользователей/контролей берём все партии этого time_class.
        if int(user_id) == OWNER_USER_ID and str(time_class) == "bullet":
            if not is_primary(tc_raw):
                pass
            else:
                piw = (r[5] or "").lower() == username.lower()
                t = _compute_avg_time(r[6], piw, tc_raw)
                if t is not None:
                    all_times.append(t)
        else:
            piw = (r[5] or "").lower() == username.lower()
            t = _compute_avg_time(r[6], piw, tc_raw)
            if t is not None:
                all_times.append(t)

        agg = _get_aggression(r[7])
        aggs.append(agg)
        if agg > 8.0:
            hunter_games += 1

    coefs = _normalized_coefs()
    avg_time = statistics.mean(all_times) if all_times else 0
    speedr = speed_rating(avg_time, coefs) if avg_time > 0 else 0
    avg_agg = statistics.mean(aggs) if aggs else 0
    aggr_r = round(aggression_rating(avg_agg))
    conv_pct, cascade_pct = _compute_state_pcts(conn, start_ts, end_ts, user_id, time_class)
    st_r = round(state_rating(conv_pct, cascade_pct))

    try:
        combr = round(combined_rating(gamr, speedr, aggr_r=aggr_r, state_r=st_r, coefs=coefs))
    except TypeError:
        combr = round(combined_rating(gamr, speedr, coefs=coefs))

    delta = combr - round(avg_my) if avg_my else 0

    stddev = statistics.stdev(acpls) if len(acpls) > 1 else 0
    hunter_pct = (hunter_games / n) * 100

    return {
        "games": n,
        "avg_my": round(avg_my),
        "avg_opp": round(avg_opp),
        "perf": round(perf),
        "acpl": round(avg_acpl, 1),
        "gamr": round(gamr),
        "speedr": round(speedr),
        "aggr_r": aggr_r,
        "state_r": st_r,
        "combr": combr,
        "delta": round(delta),
        "stddev": round(stddev, 1),
        "aggression": round(avg_agg, 1),
        "hunter_pct": round(hunter_pct),
    }


def save_snapshot(conn, date_str, m, notes="", user_id: int = OWNER_USER_ID):
    _ensure_monitoring_schema(conn)
    uid = int(user_id) if user_id else OWNER_USER_ID
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO monitoring_log
        (user_id, date, games, avg_my_rating, avg_opp_rating, perf_rating, acpl,
         game_r, speed_r, combined_r, delta, stddev_acpl, aggression, hunter_pct, notes)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(user_id, date) DO UPDATE SET
            games = excluded.games,
            avg_my_rating = excluded.avg_my_rating,
            avg_opp_rating = excluded.avg_opp_rating,
            perf_rating = excluded.perf_rating,
            acpl = excluded.acpl,
            game_r = excluded.game_r,
            speed_r = excluded.speed_r,
            combined_r = excluded.combined_r,
            delta = excluded.delta,
            stddev_acpl = excluded.stddev_acpl,
            aggression = excluded.aggression,
            hunter_pct = excluded.hunter_pct,
            notes = excluded.notes
        """,
        (
            uid, date_str, m["games"], m["avg_my"], m["avg_opp"], m["perf"], m["acpl"],
            m["gamr"], m["speedr"], m["combr"], m["delta"], m["stddev"],
            m["aggression"], m["hunter_pct"], notes,
        ),
    )
    conn.commit()


def _save_for_scope(conn, date_str, user_id, time_class, notes, window_days):
    m = calc_metrics_for_window(
        conn, date_str, window_days=window_days,
        user_id=user_id, time_class=time_class,
    )
    if not m:
        return False
    save_snapshot(conn, date_str, m, notes=notes, user_id=user_id)
    return True


def save_daily_snapshot(notes=""):
    """Вызывается из 10_psych_rating.py. Делает снапшот за сегодня (1 день) для всех активных пользователей/контролей."""
    conn = _conn()
    _ensure_monitoring_schema(conn)
    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    saved_any = False
    for user in _common.get_active_users():
        uid = int(user["id"])
        tcs = _common.get_time_classes_for_user(uid, conn=conn, days=1)
        for tc in tcs:
            m = calc_metrics_for_window(conn, today_str, window_days=1, user_id=uid, time_class=tc)
            if not m:
                continue
            save_snapshot(conn, today_str, m, notes=notes, user_id=uid)
            saved_any = True
            print(
                f"✅ Снапшот user={uid} ({user.get('username','?')}) {tc} за {today_str}: "
                f"{m['games']} игр, CombR {m['combr']}, Δ {m['delta']:+d}"
            )

    if not saved_any:
        print(f"⚠️ Нет партий за {today_str} — снапшот не создан.")
    conn.close()


def backfill_data(conn, days=90, user_id=0, time_class: str | None = None):
    """
    Backfill за N дней.
    user_id=0 — все активные пользователи.
    time_class=None или 'all' — все встречающиеся у пользователя контроли; иначе конкретный.
    """
    _ensure_monitoring_schema(conn)
    print(f"🔄 Запуск Backfill за {days} дней (скользящее окно 7 дней)...")
    today = datetime.now(timezone.utc)

    if int(user_id) > 0:
        users = [u for u in _common.get_active_users() if int(u["id"]) == int(user_id)]
        if not users:
            u = _common.get_user_by_id(user_id)
            users = [u] if u else []
    else:
        users = _common.get_active_users()

    for user in users:
        uid = int(user["id"])
        if time_class and str(time_class).lower() not in ("all", ""):
            tcs = [str(time_class).lower()]
        else:
            tcs = _common.get_time_classes_for_user(uid, conn=conn, days=days)
        for tc in tcs:
            print(f"👤 Backfill user={uid} ({user.get('username','?')}) tc={tc}")
            for i in range(days, -1, -1):
                target_dt = today - timedelta(days=i)
                date_str = target_dt.strftime("%Y-%m-%d")
                m = calc_metrics_for_window(
                    conn, date_str, window_days=7, user_id=uid, time_class=tc
                )
                if m:
                    save_snapshot(conn, date_str, m, notes="Backfill (авто)", user_id=uid)
                    if i % 10 == 0:
                        print(f"  ✅ {date_str}: {m['games']} игр, CombR {m['combr']}, Δ {m['delta']:+d}")
    print("✅ Backfill завершен.\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--backfill", type=int, default=0, help="Заполнить историю за N дней")
    parser.add_argument("--note", type=str, default="", help="Заметка к сегодняшнему дню")
    parser.add_argument("--user-id", type=int, default=0, help="0 = все активные")
    parser.add_argument("--time-class", type=str, default="bullet", help="bullet/blitz/rapid/all")
    args = parser.parse_args()

    conn = _conn()
    if args.backfill > 0:
        backfill_data(conn, args.backfill, user_id=args.user_id, time_class=args.time_class)
    save_daily_snapshot(notes=args.note)
    conn.close()