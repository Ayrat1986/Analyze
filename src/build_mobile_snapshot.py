# File: src/build_mobile_snapshot.py
# Repo: Ayrat1986/Analyze
# Version: v1.1
# Date: 2026-12-30
# Изменения v1.1:
#  - Дополнительно пишет предсказуемый файл по нику:
#    data/mobile_snapshots/<provider>_<clean_username>_<tc>.json
#    (чтобы новый пользователь мог получить снапшот без знания user_id).
#  - Сохранены per-user пути: data/mobile_snapshot_<tc>.json (u1)
#    и data/cache/u<id>/mobile_snapshot_<tc>.json (u2+).
# ============================================================
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.dirname(os.path.abspath(__file__))
for _p in (BASE_DIR, SRC_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import _common
from core.метрики import (
    game_rating,
    speed_rating,
    state_rating,
    combined_rating,
    perf_rating,
)
try:
    from core.метрики import aggression_rating
except ImportError:
    aggression_rating = None

from core.terms import map_form_state, build_public_glossary

DB_FILE = str(_common.BASE_DIR / "data" / "chess.db")
WINDOW_DAYS = 90


def _percentile(vals: list[float], p: float) -> float | None:
    if not vals:
        return None
    s = sorted(vals)
    k = (len(s) - 1) * p
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return float(s[int(k)])
    return float(s[f] * (c - k) + s[c] * (k - f))


def _stddev(vals: list[float]) -> float | None:
    if len(vals) < 2:
        return None
    mean = sum(vals) / len(vals)
    var = sum((x - mean) ** 2 for x in vals) / (len(vals) - 1)
    return math.sqrt(var)


def _clean_name(name: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9_.-]+", "_", (name or "").strip().lower())
    return s[:64] or "unknown"


def _estimate_avg_time(rows, my_username: str) -> float | None:
    if not my_username:
        return None
    total_used = 0.0
    total_moves = 0
    for r in rows:
        clocks_raw = r["clocks"]
        if not clocks_raw:
            continue
        try:
            clocks = json.loads(clocks_raw)
        except Exception:
            continue
        if not isinstance(clocks, list) or not clocks:
            continue
        tc = str(r["time_control"] or "")
        base = None
        try:
            part = tc.split("+")[0].strip().lower()
            if part.endswith("s"):
                base = float(part[:-1])
            else:
                v = float(part)
                base = v * 60 if v < 60 else v
        except Exception:
            base = None
        if not base or base <= 0:
            continue

        last = clocks[-1]
        my_rem = None
        try:
            if isinstance(last, dict):
                my_rem = last.get("white") if r["is_white"] else last.get("black")
            elif isinstance(last, (list, tuple)) and len(last) >= 2:
                my_rem = last[0] if r["is_white"] else last[1]
            elif isinstance(last, (int, float)):
                my_rem = last
        except Exception:
            my_rem = None
        if my_rem is None:
            continue

        used = max(0.0, base - float(my_rem))
        moves = int(r["game_length"] or 0)
        if moves <= 0:
            continue
        total_used += used
        total_moves += moves

    if total_moves <= 0:
        return None
    return total_used / total_moves


def _build_for_user(conn: sqlite3.Connection, user: dict, tc: str) -> dict:
    uid = int(user["id"])
    username = str(user.get("username") or "")
    provider = str(user.get("provider") or "").lower()
    since_ts = int(time.time()) - WINDOW_DAYS * 86400

    rows = conn.execute(
        """
        SELECT url, end_time, white, black, my_rating, opp_rating, won, draw,
               acpl, game_length, time_control, clocks, flag_result,
               timeout_at_move, max_eval_advantage, is_lag, is_cheater
        FROM games
        WHERE user_id = ? AND time_class = ? AND end_time >= ?
          AND COALESCE(is_cheater, 0) = 0
        ORDER BY end_time DESC
        """,
        (uid, tc, since_ts),
    ).fetchall()

    games = []
    for r in rows:
        d = dict(r)
        white = str(d.get("white") or "")
        is_white = white.lower() == username.lower() if username else False
        d["is_white"] = is_white
        games.append(d)

    total = len(games)
    if total == 0:
        return {
            "snapshot_version": 1,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "user_id": uid,
            "username": username,
            "provider": provider,
            "time_class": tc,
            "window_days": WINDOW_DAYS,
            "metrics": None,
            "public_labels": build_public_glossary("ru"),
            "message": "Нет партий в окне 90 дней",
        }

    wins = sum(1 for g in games if int(g.get("won") or 0) == 1)
    draws = sum(1 for g in games if int(g.get("draw") or 0) == 1)
    score_points = wins + 0.5 * draws
    winrate = wins / total * 100.0

    acpl_vals = [float(g["acpl"]) for g in games if g.get("acpl") and float(g["acpl"]) > 0]
    avg_acpl = sum(acpl_vals) / len(acpl_vals) if acpl_vals else None
    p10 = _percentile(acpl_vals, 0.10)
    p50 = _percentile(acpl_vals, 0.50)
    p90 = _percentile(acpl_vals, 0.90)
    std = _stddev(acpl_vals)

    avg_opp_vals = [float(g["opp_rating"]) for g in games if g.get("opp_rating")]
    avg_opp = sum(avg_opp_vals) / len(avg_opp_vals) if avg_opp_vals else 0.0
    my_rating_vals = [float(g["my_rating"]) for g in games if g.get("my_rating")]
    avg_my = sum(my_rating_vals) / len(my_rating_vals) if my_rating_vals else 0.0

    timeouts = sum(
        1 for g in games
        if (g.get("timeout_at_move") is not None)
        or (str(g.get("flag_result") or "").strip().lower() in ("flag", "timeout"))
    )
    timeouts_pct = timeouts / total * 100.0

    dropped_adv = sum(
        1 for g in games
        if (g.get("max_eval_advantage") is not None)
        and float(g.get("max_eval_advantage") or 0) >= 300.0
        and int(g.get("won") or 0) == 0
        and int(g.get("draw") or 0) == 0
    )
    dropped_adv_pct = dropped_adv / total * 100.0

    blunder_rows = conn.execute(
        """
        SELECT b.game_url, b.move_num
        FROM blunders b
        JOIN games g ON g.user_id = b.user_id AND g.url = b.game_url
        WHERE b.user_id = ? AND g.time_class = ? AND g.end_time >= ?
          AND b.is_my_blunder = 1 AND COALESCE(b.is_berserk, 0) = 0
        ORDER BY b.game_url, b.move_num
        """,
        (uid, tc, since_ts),
    ).fetchall()
    per_game_moves: dict[str, list[int]] = {}
    for url, mv in blunder_rows:
        if mv is None:
            continue
        per_game_moves.setdefault(str(url), []).append(int(mv))
    cascade_games = 0
    for url, moves in per_game_moves.items():
        moves = sorted(moves)
        if any(moves[i + 1] - moves[i] <= 5 for i in range(len(moves) - 1)):
            cascade_games += 1
    cascade_pct = (cascade_games / len(per_game_moves) * 100.0) if per_game_moves else 0.0

    game_r = game_rating(avg_acpl) if avg_acpl is not None else None
    avg_time = _estimate_avg_time(games, username)
    speed_r = speed_rating(avg_time) if avg_time and avg_time > 0 else None
    state_r = state_rating(dropped_adv_pct, cascade_pct)

    aggr_r = None
    if aggression_rating is not None:
        # Если в будущем появится быстрый расчёт агрессии, можно подставить.
        pass

    perf = perf_rating(avg_opp, wins, draws, total)

    combined_r = None
    if game_r is not None and speed_r is not None:
        combined_r = combined_rating(
            game_r, speed_r, aggr_r=aggr_r, state_r=state_r
        )

    metrics = {
        "games": total,
        "winrate_pct": round(winrate, 1),
        "score_points": round(score_points, 1),
        "avg_my_rating": round(avg_my, 1) if avg_my else None,
        "avg_opp_rating": round(avg_opp, 1) if avg_opp else None,
        "acpl": round(avg_acpl, 1) if avg_acpl is not None else None,
        "acpl_p10": round(p10, 1) if p10 is not None else None,
        "acpl_p50": round(p50, 1) if p50 is not None else None,
        "acpl_p90": round(p90, 1) if p90 is not None else None,
        "stddev_acpl": round(std, 1) if std is not None else None,
        "accuracy_rating": round(game_r, 1) if game_r is not None else None,
        "pace_rating": round(speed_r, 1) if speed_r is not None else None,
        "initiative_rating": round(aggr_r, 1) if aggr_r is not None else None,
        "stability_rating": round(state_r, 1) if state_r is not None else None,
        "overall_rating": round(combined_r, 1) if combined_r is not None else None,
        "perf_rating": round(perf, 1) if perf is not None else None,
        "form_state": map_form_state(combined_r),
        "timeouts_pct": round(timeouts_pct, 1),
        "dropped_advantage_pct": round(dropped_adv_pct, 1),
        "error_cascade_pct": round(cascade_pct, 1),
        "avg_time_sec": round(avg_time, 2) if avg_time else None,
    }

    return {
        "snapshot_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "user_id": uid,
        "username": username,
        "provider": provider,
        "time_class": tc,
        "window_days": WINDOW_DAYS,
        "metrics": metrics,
        "public_labels": build_public_glossary("ru"),
    }


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = str(path) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, str(path))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--user-id", type=int, default=int(os.environ.get("ANALYZE_USER_ID", "0") or 0))
    parser.add_argument("--time-class", type=str, default=os.environ.get("ANALYZE_TIME_CLASS", "bullet"))
    args = parser.parse_args()

    tc = str(args.time_class or "bullet").strip().lower()
    if tc not in _common.VALID_TIME_CLASSES:
        tc = "bullet"

    if not os.path.exists(DB_FILE):
        print(f"❌ БД не найдена: {DB_FILE}")
        return

    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    try:
        if args.user_id > 0:
            u = _common.get_user_by_id(args.user_id)
            users = [u] if u else []
        else:
            users = _common.get_active_users()

        if not users:
            print("❌ Нет пользователей для снапшота.")
            return

        for u in users:
            uid = int(u["id"])
            username = str(u.get("username") or "").strip()
            provider = str(u.get("provider") or "chesscom").strip().lower()
            snap = _build_for_user(conn, u, tc)

            # 1) Основной per-user путь
            out_path = Path(_common.cache_path(uid, f"mobile_snapshot_{tc}.json"))
            _write_json(out_path, snap)

            # 2) Предсказуемый путь по нику (для новых пользователей из приложения)
            if username:
                clean = _clean_name(username)
                named_path = _common.BASE_DIR / "data" / "mobile_snapshots" / f"{provider}_{clean}_{tc}.json"
                _write_json(named_path, snap)

            print(f"✅ user_id={uid} ({provider}/{username}) tc={tc} → {out_path}")
    finally:
        conn.close()


if __name__ == "__main__":
    main()