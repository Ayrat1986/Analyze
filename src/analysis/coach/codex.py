# File: src/analysis/coach/codex.py
# Repo: Ayrat1986/Analyze
# Version: v29.2
# Date: 2026-12-24
# Изменения v29.2:
#  - Мультипользовательский фильтр: get_metrics(conn, user_id, time_class),
#    report_codex_advice(user_id, time_class).
#  - Все SELECT к games/blunders фильтруются через _scope(user_id, time_class).
#  - Joins blunders↔games по composite FK (g.user_id = b.user_id, g.url = b.game_url).
#  - player берётся через get_player_for_user(user_id).
# ============================================================
import os
import sqlite3
import json
import random
import statistics
from datetime import datetime, timezone, timedelta

import _common
from core.метрики import STOCKFISH_BASE, SPEED_PENALTY_K, game_rating, speed_rating
from core.time_control import parse_time_control_strict, is_primary, PRIMARY_BASE_SEC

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
RULES_FILE = str(_common.BASE_DIR / "data" / "codex_rules.json")
REPORTS_DIR = str(_common.REPORTS_DIR)
PLAYER = _common.CONFIG.get("player", "")

SESSION_LIMIT = 14
SESSION_GAP_SEC = 1800  # 30 минут, синхронно с behavior_tracker.py


def _conn():
    return sqlite3.connect(DB_FILE)


def _normalized_coefs() -> dict:
    return {
        "speed_b": float(STOCKFISH_BASE),
        "speed_k": -abs(float(SPEED_PENALTY_K)),
    }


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


def _compute_avg_time_window(
    cur,
    user_id: int,
    time_class: str,
    days: int = 90,
) -> float:
    clause, scope_params = _scope(user_id, time_class)
    ts = int((datetime.now(timezone.utc) - timedelta(days=days)).timestamp())
    cur.execute(
        f"""
        SELECT clocks, white, time_control FROM games
        WHERE {clause} AND end_time >= ?
          AND acpl > 0 AND clocks IS NOT NULL AND clocks != '[]'
        """,
        (*scope_params, ts),
    )
    player_low = (_player_for(user_id) or "").lower()
    all_times = []
    for clocks_raw, white, tc in cur.fetchall():
        if not is_primary(tc):
            continue
        try:
            clocks = json.loads(clocks_raw)
            if not clocks:
                continue
        except Exception:
            continue

        base_sec, inc_sec, _ = parse_time_control_strict(tc or "")
        if base_sec is None:
            base_sec = PRIMARY_BASE_SEC
        inc = inc_sec or 0

        player_is_white = (white or "").lower() == player_low
        start_ply = 0 if player_is_white else 1
        game_times = []
        for ply in range(start_ply, len(clocks), 2):
            curr_clock = clocks[ply]
            if curr_clock is None:
                continue
            prev_clock = clocks[ply - 2] if ply >= 2 else base_sec
            if prev_clock is None:
                continue
            t = prev_clock - curr_clock + inc
            if 0 <= t < 30:
                game_times.append(t)

        if game_times:
            all_times.append(statistics.mean(game_times))

    return statistics.mean(all_times) if all_times else 0


def _compute_aggression_2700(cur, user_id: int, time_class: str):
    clause, scope_params = _scope(user_id, time_class)
    cur.execute(
        f"""
        SELECT eval_history FROM games
        WHERE {clause} AND opp_rating >= 2700
          AND eval_history IS NOT NULL AND eval_history != '[]'
        """,
        scope_params,
    )
    agg_values = []
    for (raw,) in cur.fetchall():
        try:
            hist = json.loads(raw)
        except Exception:
            continue
        if not hist:
            continue
        agg = 0
        prev = None
        for move, ev in hist:
            if prev is not None and ev - prev >= 50:
                agg += 1
            prev = ev
        agg_values.append(agg)
    return statistics.mean(agg_values) if agg_values else None


def _compute_session_buckets(cur, user_id: int, time_class: str):
    """Группирует партии пользователя в сессии (gap >= 30 мин) и считает спад после 14-й партии."""
    clause, scope_params = _scope(user_id, time_class)
    cur.execute(
        f"""
        SELECT end_time, acpl
        FROM games
        WHERE {clause} AND acpl > 0 AND end_time IS NOT NULL
        ORDER BY end_time ASC
        """,
        scope_params,
    )
    buckets = {
        "1-5": [], "6-10": [], "11-20": [], "21-30": [],
        "31-50": [], "51-100": [], "101+": [],
    }
    within_limit = []
    over_limit = []

    prev_ts = None
    rn = 0
    for end_time, acpl in cur.fetchall():
        if prev_ts is None or (end_time - prev_ts) >= SESSION_GAP_SEC:
            rn = 1
        else:
            rn += 1
        prev_ts = end_time

        if rn <= 5:
            b = "1-5"
        elif rn <= 10:
            b = "6-10"
        elif rn <= 20:
            b = "11-20"
        elif rn <= 30:
            b = "21-30"
        elif rn <= 50:
            b = "31-50"
        elif rn <= 100:
            b = "51-100"
        else:
            b = "101+"
        buckets[b].append(acpl)

        if rn <= SESSION_LIMIT:
            within_limit.append(acpl)
        else:
            over_limit.append(acpl)

    bucket_avgs = {
        k: statistics.mean(vals)
        for k, vals in buckets.items()
        if vals
    }
    endurance_drop = (
        round(statistics.mean(over_limit) - statistics.mean(within_limit), 1)
        if within_limit and over_limit else None
    )
    return bucket_avgs, endurance_drop


def get_metrics(
    conn,
    user_id: int = OWNER_USER_ID,
    time_class: str = DEFAULT_TIME_CLASS,
):
    tc = validate_time_class(time_class)
    clause, scope_params = _scope(user_id, tc)
    clause_g, scope_params_g = _scope(user_id, tc, alias="g")

    cur = conn.cursor()
    metrics = {}

    cur.execute(
        f"""
        SELECT ROUND(AVG(critical_moments), 1) FROM games
        WHERE {clause} AND critical_moments IS NOT NULL
        """,
        scope_params,
    )
    metrics["avg_chaos_index"] = cur.fetchone()[0] or 0

    cur.execute(
        f"""
        SELECT ROUND(AVG(acpl_middlegame), 1) FROM games
        WHERE {clause} AND acpl_middlegame > 0
        """,
        scope_params,
    )
    metrics["acpl_middlegame"] = cur.fetchone()[0] or 0

    cur.execute(
        f"""
        SELECT ROUND(AVG(acpl_opening), 1) FROM games
        WHERE {clause} AND acpl_opening > 0
        """,
        scope_params,
    )
    metrics["acpl_opening"] = cur.fetchone()[0] or 0

    cur.execute(
        f"""
        SELECT ROUND(AVG(acpl_endgame), 1) FROM games
        WHERE {clause} AND acpl_endgame > 0
          AND reason NOT LIKE '%просроч%' AND reason NOT LIKE '%time%'
        """,
        scope_params,
    )
    metrics["acpl_endgame"] = cur.fetchone()[0] or 0

    cur.execute(
        f"""
        SELECT
            COUNT(*),
            SUM(CASE WHEN won = 0 AND draw = 0
                      AND (reason LIKE '%просроч%' OR timeout_at_move IS NOT NULL)
                     THEN 1 ELSE 0 END)
        FROM games
        WHERE {clause} AND max_eval_advantage >= 300
        """,
        scope_params,
    )
    total_adv, timeout_adv = cur.fetchone()
    metrics["timeout_losses_percent"] = (timeout_adv / total_adv * 100) if total_adv else 0

    for rng, lo, hi in [("2400", 2400, 2500), ("2600", 2600, 2700)]:
        cur.execute(
            f"""
            SELECT COUNT(*), SUM(won) FROM games
            WHERE {clause} AND opp_rating >= ? AND opp_rating < ?
            """,
            (*scope_params, lo, hi),
        )
        total, wins = cur.fetchone()
        metrics[f"winrate_{rng}"] = (wins / total * 100) if total else 0

    # cascade_tilt_percent: composite join
    cur.execute(
        f"""
        SELECT COUNT(*)
        FROM blunders b
        JOIN games g ON g.user_id = b.user_id AND g.url = b.game_url
        WHERE {clause_g}
          AND b.is_my_blunder=1 AND b.is_berserk=0 AND b.is_instant=0
        """,
        scope_params_g,
    )
    total_blunders = cur.fetchone()[0] or 1

    cur.execute(
        f"""
        SELECT COUNT(*) FROM (
            SELECT DISTINCT b2.game_url, b2.move_num
            FROM blunders b1
            JOIN games g ON g.user_id = b1.user_id AND g.url = b1.game_url
            JOIN blunders b2 ON b2.user_id = b1.user_id AND b2.game_url = b1.game_url
            WHERE {clause_g}
              AND b1.is_my_blunder=1 AND b2.is_my_blunder=1
              AND b1.is_berserk=0 AND b1.is_instant=0
              AND b2.is_berserk=0 AND b2.is_instant=0
              AND b2.move_num > b1.move_num AND (b2.move_num - b1.move_num) <= 5
        )
        """,
        scope_params_g,
    )
    cascades = cur.fetchone()[0] or 0
    metrics["cascade_tilt_percent"] = (cascades / total_blunders * 100) if total_blunders else 0

    cur.execute(
        f"""
        SELECT ROUND(AVG(momentum_after_blunder), 1) FROM games
        WHERE {clause} AND momentum_after_blunder > 0
        """,
        scope_params,
    )
    metrics["momentum_after_blunder"] = cur.fetchone()[0] or 0

    for eco in ["D04", "B18"]:
        cur.execute(
            f"""
            SELECT COUNT(*), SUM(won) FROM games
            WHERE {clause} AND substr(eco, 1, 3) = ?
            """,
            (*scope_params, eco),
        )
        total, wins = cur.fetchone()
        metrics[f"winrate_{eco}"] = (wins / total * 100) if total else 0

    for hour in ["19", "02"]:
        cur.execute(
            f"""
            SELECT ROUND(AVG(acpl), 1) FROM games
            WHERE {clause} AND acpl > 0
              AND strftime('%H', datetime(end_time, 'unixepoch', '+3 hours')) = ?
            """,
            (*scope_params, hour),
        )
        metrics[f"acpl_{hour}"] = cur.fetchone()[0] or 0

    bucket_avgs, endurance_drop = _compute_session_buckets(cur, user_id, tc)
    for b_name, avg_val in bucket_avgs.items():
        metrics[f"acpl_bucket_{b_name.replace('-', '_').replace('+', '')}"] = avg_val
    metrics["endurance_drop"] = endurance_drop

    # avg_time, delta (90д)
    avg_time = _compute_avg_time_window(cur, user_id, tc, days=90)
    if avg_time > 0:
        metrics["avg_time"] = round(avg_time, 2)
        ts_90 = int((datetime.now(timezone.utc) - timedelta(days=90)).timestamp())
        cur.execute(
            f"""
            SELECT ROUND(AVG(acpl), 1) FROM games
            WHERE {clause} AND end_time >= ? AND acpl > 0
            """,
            (*scope_params, ts_90),
        )
        acpl_90 = cur.fetchone()[0] or 0
        if acpl_90 > 0:
            game_r = game_rating(acpl_90)
            speed_r = speed_rating(avg_time, _normalized_coefs())
            metrics["delta"] = round(game_r - speed_r, 1)
        else:
            metrics["delta"] = None
    else:
        metrics["avg_time"] = None
        metrics["delta"] = None

    metrics["aggression_2700"] = _compute_aggression_2700(cur, user_id, tc)

    return metrics


def check_rules(metrics):
    if not os.path.exists(RULES_FILE):
        return []
    with open(RULES_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
    matched = []
    for rule in data.get("rules", []):
        if "trigger" not in rule:
            continue
        metric = rule["trigger"]["metric"]
        if metric not in metrics:
            continue
        val = metrics[metric]
        if val is None:
            continue
        op = rule["trigger"]["operator"]
        th = rule["trigger"]["value"]
        is_triggered = False
        if op == ">" and val > th:
            is_triggered = True
        elif op == ">=" and val >= th:
            is_triggered = True
        elif op == "<" and val < th:
            is_triggered = True
        elif op == "<=" and val <= th:
            is_triggered = True
        if is_triggered:
            matched.append({
                "name": rule["name"],
                "advice": rule["advice"],
                "mantra": rule.get("mantra", ""),
                "metric_val": val,
                "priority": rule.get("priority", 1),
                "tag": rule.get("tag", "Разное"),
            })
    return matched


def report_codex_advice(
    user_id: int = OWNER_USER_ID,
    time_class: str = DEFAULT_TIME_CLASS,
):
    if not os.path.exists(DB_FILE):
        print("⚠️ codex_advice пропущен.")
        return
    tc = validate_time_class(time_class)
    clause, scope_params = _scope(user_id, tc)

    conn = _conn()
    metrics = get_metrics(conn, user_id=user_id, time_class=tc)
    all_matched = check_rules(metrics)
    by_tag = {}
    for r in all_matched:
        by_tag.setdefault(r["tag"], []).append(r)
    sorted_tags = sorted(
        by_tag.keys(),
        key=lambda t: max(r["priority"] for r in by_tag[t]),
        reverse=True,
    )

    rng = random.Random(datetime.now().strftime("%Y-%m-%d"))
    final_selection = []
    for tag in sorted_tags:
        rules_in_tag = sorted(by_tag[tag], key=lambda x: (-x["priority"], x["name"]))
        final_selection.append(rng.choice(rules_in_tag[:2]))
    final_selection = final_selection[:5]

    end_drop = metrics.get("endurance_drop")

    path = os.path.join(REPORTS_DIR, "codex_advice.txt")
    with open(path, "w", encoding="utf-8") as f:
        def w(line=""):
            print(line)
            f.write(line + "\n")

        w("=" * 60)
        w(" 🧠 СОВЕТЫ AI-ТРЕНЕРА")
        w("=" * 60)
        w(f"user_id={user_id} | time_class={tc}")
        w(f"Сформирован: {datetime.now().strftime('%Y-%m-%d %H:%M')}")
        w()
        if not final_selection:
            w("✅ Сегодня все показатели в норме.")
        else:
            w("🚨 ТОП-5 КРИТИЧНЫХ ПРАВИЛ КОДЕКСА:")
            for r in final_selection:
                w(f"\n[{r['tag']}] {r['name']} (Текущее: {r['metric_val']:.1f})")
                w(f"  💡 {r['advice']}")
                if r["mantra"]:
                    w(f"  🗣️ Мантра: «{r['mantra']}»")
        w()
        w("=" * 60)
        w(" 💡 ПРАВИЛО ДНЯ:")
        w("=" * 60)
        w("  «Играй не против соперника, а против хаоса в своей голове».")
        if end_drop is not None and end_drop > 3.0:
            w(f"  ⏱️ Лимит сессии: после {SESSION_LIMIT} партий — перерыв 15 мин "
              f"(спад точности на 15+ партии: {end_drop:+.1f} CP).")
        else:
            drop_txt = f"{end_drop:+.1f} CP" if end_drop is not None else "0.0 CP"
            w(f"  ⏱️ Режим сессии: выносливость стабильна (сдвиг на 15+ партии: {drop_txt}) — "
              "перерыв 5 мин только после 2 поражений подряд.")

        cur = conn.cursor()
        cur.execute(
            f"SELECT COUNT(*) FROM games WHERE {clause} AND won=1",
            scope_params,
        )
        total_wins = cur.fetchone()[0] or 0
        cur.execute(
            f"""
            SELECT COUNT(*) FROM games
            WHERE {clause} AND won=1
              AND (reason LIKE '%просроч%' OR timeout_at_move IS NOT NULL)
            """,
            scope_params,
        )
        flag_wins = cur.fetchone()[0] or 0
        flag_ratio = (flag_wins / total_wins * 100) if total_wins > 0 else 0

        if flag_ratio > 30:
            w("\n🧠 [Блок 12, п.6] Техника эндшпиля и флаги:")
            w(f"  • {flag_ratio:.1f}% твоих побед ({flag_wins} из {total_wins}) — это победы по флагу.")
            w("  • В этих партиях ты сознательно играешь на время, а не на мат.")
            w("  • Твоя задача — не «учить мат ладьёй», а контролировать время, "
              "когда у соперника осталось < 10 секунд.")
    conn.close()
    print(f"\n✅ {path}")