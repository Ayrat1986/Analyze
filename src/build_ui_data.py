# src/build_ui_data.py
import math
import sqlite3
import statistics
import time
from contextlib import closing
from pathlib import Path
from typing import Any

from export_ui import export_all

WINDOWS_DAYS: dict[str, int | None] = {
    "1d": 1,
    "7d": 7,
    "30d": 30,
    "90d": 90,
    "365d": None,  # Вся история в базе
}


def _connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn


def _table_cols(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table});").fetchall()}


def _pick_col(cols: set[str], candidates: list[str], default: str = "NULL") -> str:
    for c in candidates:
        if c in cols:
            return c
    return default


def _classify_blade(combr: int) -> str:
    if combr >= 2650:
        return "🗡️ Острый Клинок"
    if combr >= 2550:
        return "⚔️ Боевой Клинок"
    if combr >= 2450:
        return "🪵 Тупеющий Клинок"
    if combr >= 2350:
        return "🧱 Ржавый Клинок"
    return "💀 Сломанный Клинок"


def _percentile(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    pos = (len(sorted_vals) - 1) * q
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return round(sorted_vals[lo], 1)
    return round(sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo), 1)


def _compute_window_stats(conn: sqlite3.Connection, days: int | None) -> dict[str, Any]:
    g_cols = _table_cols(conn, "games")
    b_cols = _table_cols(conn, "blunders") if _table_cols(conn, "blunders") else set()

    ts_col = _pick_col(g_cols, ["end_time", "played_at", "timestamp", "created_at"])
    rating_col = _pick_col(g_cols, ["my_rating", "rating"], "2500")
    opp_col = _pick_col(g_cols, ["opp_rating", "opponent_rating"], "2500")
    score_col = _pick_col(g_cols, ["my_score", "score", "result_num"], "0.5")
    acpl_col = _pick_col(g_cols, ["acpl", "my_acpl"], "45")
    term_col = _pick_col(g_cols, ["termination", "end_reason"], "''")
    url_col = _pick_col(g_cols, ["url", "game_url", "id"], "rowid")

    where_sql = "1=1"
    params: list[Any] = []
    if days is not None and ts_col != "NULL":
        cutoff = int(time.time()) - days * 86400
        where_sql = f"{ts_col} >= ?"
        params.append(cutoff)

    rows = conn.execute(
        f"""
        SELECT
            {url_col} AS game_url,
            {rating_col} AS my_rating,
            {opp_col} AS opp_rating,
            {score_col} AS score,
            {acpl_col} AS acpl,
            {term_col} AS termination,
            {ts_col} AS ts
        FROM games
        WHERE {where_sql}
        ORDER BY {ts_col} ASC
        """,
        params,
    ).fetchall()

    n_games = len(rows)
    if n_games == 0:
        return {"n_games": 0, "kpi": {}, "contours": {}, "acpl_band": {}, "middlegame": {}, "psychology": {}, "time": {}}

    ratings = [int(r["my_rating"] or 2500) for r in rows]
    opps = [int(r["opp_rating"] or 2500) for r in rows]
    scores = [float(r["score"] if r["score"] is not None else 0.5) for r in rows]
    acpls = sorted(float(r["acpl"]) for r in rows if r["acpl"] is not None)

    cur_rating = ratings[-1]
    home_rating = round(sum(ratings) / n_games)
    avg_opp = sum(opps) / n_games
    win_rate = sum(scores) / n_games
    perf = round(avg_opp + 800 * (win_rate - 0.5))

    p10 = _percentile(acpls, 0.10)
    p50 = _percentile(acpls, 0.50)
    p90 = _percentile(acpls, 0.90)
    std_acpl = round(statistics.pstdev(acpls), 1) if len(acpls) > 1 else 0.0

    timeouts = sum(1 for r in rows if "time" in str(r["termination"] or "").lower())
    timeout_pct = round(100.0 * timeouts / n_games, 1)

    # Расчёт 4 контуров (если в dashboard_helpers есть калиброванная функция — используем её)
    try:
        from dashboard_helpers import calc_window_contours  # type: ignore
        contours = calc_window_contours([dict(r) for r in rows])
    except Exception:
        game_r = round(2920 - p50 * 8.1) if p50 else home_rating
        state_r = round(home_rating - timeout_pct * 2.2)
        speed_r = round((game_r + home_rating) / 2)
        aggr_r = round(home_rating + (win_rate - 0.5) * 140)
        contours = {
            "game_r": game_r,
            "speed_r": speed_r,
            "aggr_r": aggr_r,
            "state_r": state_r,
            "d_gs": game_r - speed_r,
            "d_as": aggr_r - state_r,
        }

    combr = round(
        0.35 * contours["game_r"]
        + 0.25 * contours["speed_r"]
        + 0.20 * contours["aggr_r"]
        + 0.20 * contours["state_r"]
    )
    delta = combr - home_rating

    # Зевки и миттельшпиль по окну
    pattern_counts: dict[str, int] = {}
    move_buckets = {"11-15": [], "16-20": [], "21-25": [], "26-30": []}
    first_blunder_moves: list[int] = []

    if b_cols:
        g_urls = [r["game_url"] for r in rows if r["game_url"] is not None]
        if g_urls:
            placeholders = ",".join("?" for _ in g_urls)
            b_url_col = _pick_col(b_cols, ["game_url", "url"])
            ply_col = _pick_col(b_cols, ["ply", "move_num", "move_number"], "0")
            tag_col = _pick_col(b_cols, ["pattern_tag", "tag"], "'blunder'")
            t_col = _pick_col(b_cols, ["time_spent", "move_time"], "NULL")
            my_b_filter = "AND is_my_blunder = 1" if "is_my_blunder" in b_cols else ""

            b_rows = conn.execute(
                f"""
                SELECT {b_url_col} AS g_url, {ply_col} AS ply, {tag_col} AS tag, {t_col} AS t_spent
                FROM blunders
                WHERE {b_url_col} IN ({placeholders}) {my_b_filter}
                ORDER BY {ply_col} ASC
                """,
                g_urls,
            ).fetchall()

            seen_first: set[Any] = set()
            for b in b_rows:
                tag = str(b["tag"] or "blunder")
                pattern_counts[tag] = pattern_counts.get(tag, 0) + 1
                ply = int(b["ply"] or 0)
                move_no = (ply + 1) // 2 if ply > 30 else ply
                if b["g_url"] not in seen_first and move_no > 0:
                    seen_first.add(b["g_url"])
                    first_blunder_moves.append(move_no)
                if b["t_spent"] is not None:
                    ts_val = float(b["t_spent"])
                    if 11 <= move_no <= 15:
                        move_buckets["11-15"].append(ts_val)
                    elif 16 <= move_no <= 20:
                        move_buckets["16-20"].append(ts_val)
                    elif 21 <= move_no <= 25:
                        move_buckets["21-25"].append(ts_val)
                    elif 26 <= move_no <= 30:
                        move_buckets["26-30"].append(ts_val)

    bucket_summary = {
        k: {"avg_time": round(sum(v) / len(v), 2) if v else 0.0, "blunders": len(v)}
        for k, v in move_buckets.items()
    }
    first_blunder_med = int(statistics.median(first_blunder_moves)) if first_blunder_moves else 0

    all_move_times = [v for vals in move_buckets.values() for v in vals]
    avg_move_time = round(sum(all_move_times) / len(all_move_times), 2) if all_move_times else 0.0
    low_time_blunders = sum(1 for v in all_move_times if v <= 3.0)

    return {
        "n_games": n_games,
        "kpi": {
            "rating": cur_rating,
            "home_rating": home_rating,
            "combr": combr,
            "perf": perf,
            "acpl_median": p50,
            "delta": delta,
            "blade": _classify_blade(combr),
        },
        "contours": contours,
        "acpl_band": {"p10": p10, "p50": p50, "p90": p90, "std": std_acpl},
        "middlegame": {
            "buckets": bucket_summary,
            "first_blunder_median_move": first_blunder_med,
            "sliv_plus3_pct": 0.0,
        },
        "psychology": {
            "patterns": pattern_counts,
            "first_blunder_move": first_blunder_med,
        },
        "time": {
            "timeout_count": timeouts,
            "timeout_pct": timeout_pct,
            "avg_move_time": avg_move_time,
            "low_time_blunders": low_time_blunders,
        },
    }


def _build_deck(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    try:
        from deck import build_daily_deck  # type: ignore
        items = build_daily_deck(conn)
        if items:
            return items[:20]
    except Exception:
        pass

    b_cols = _table_cols(conn, "blunders")
    if not b_cols:
        return []

    fen_col = _pick_col(b_cols, ["fen_before", "fen"])
    played_col = _pick_col(b_cols, ["played_uci", "move_uci", "played_move"])
    best_col = _pick_col(b_cols, ["best_uci", "best_move"])
    if fen_col == "NULL" or played_col == "NULL" or best_col == "NULL":
        return []

    url_col = _pick_col(b_cols, ["game_url", "url"])
    tag_col = _pick_col(b_cols, ["pattern_tag", "tag"], "'blunder'")
    t_col = _pick_col(b_cols, ["time_spent", "move_time"], "NULL")
    my_b = "AND is_my_blunder = 1" if "is_my_blunder" in b_cols else ""

    rows = conn.execute(
        f"""
        SELECT
            {fen_col} AS fen,
            {played_col} AS played_uci,
            {best_col} AS best_uci,
            COALESCE(cp_loss, ABS(COALESCE(eval_before, 0) - COALESCE(eval_after, 0)), 150) AS cp_loss,
            {tag_col} AS pattern_tag,
            {url_col} AS game_url,
            {t_col} AS time_spent
        FROM blunders
        WHERE {fen_col} IS NOT NULL
          AND {played_col} IS NOT NULL
          AND {best_col} IS NOT NULL
          AND {played_col} != {best_col}
          {my_b}
        ORDER BY cp_loss DESC
        LIMIT 300
        """
    ).fetchall()

    deck: list[dict[str, Any]] = []
    used_games: set[Any] = set()
    tag_counts: dict[str, int] = {}

    for r in rows:
        fen = str(r["fen"])
        parts = fen.split()
        if len(parts) < 2:
            continue
        side = parts[1]
        g_url = r["game_url"]
        tag = str(r["pattern_tag"] or "blunder")

        if g_url and g_url in used_games:
            continue
        if tag_counts.get(tag, 0) >= 2:
            continue

        if g_url:
            used_games.add(g_url)
        tag_counts[tag] = tag_counts.get(tag, 0) + 1

        deck.append({
            "fen": fen,
            "side": side,
            "played_uci": str(r["played_uci"]),
            "best_uci": str(r["best_uci"]),
            "cp_loss": int(r["cp_loss"] or 150),
            "pattern_tag": tag,
            "game_url": g_url,
            "time_spent": float(r["time_spent"]) if r["time_spent"] is not None else None,
        })
        if len(deck) == 20:
            break

    return deck


def _build_globals(conn: sqlite3.Connection) -> dict[str, Any]:
    g_cols = _table_cols(conn, "games")
    eco_col = _pick_col(g_cols, ["eco"], "''")
    name_col = _pick_col(g_cols, ["opening", "opening_name"], "''")
    color_col = _pick_col(g_cols, ["my_color", "side", "color"], "'white'")
    score_col = _pick_col(g_cols, ["my_score", "score"], "0.5")
    acpl_col = _pick_col(g_cols, ["acpl", "my_acpl"], "45")
    opp_name_col = _pick_col(g_cols, ["opponent", "opp_name"], "NULL")
    rating_col = _pick_col(g_cols, ["my_rating", "rating"], "2500")
    ts_col = _pick_col(g_cols, ["end_time", "played_at", "timestamp"], "rowid")

    openings = [
        dict(r)
        for r in conn.execute(
            f"""
            SELECT
                {eco_col} AS eco,
                MAX({name_col}) AS name,
                {color_col} AS side,
                COUNT(*) AS games,
                ROUND(100.0 * AVG({score_col}), 1) AS score_pct,
                ROUND(AVG({acpl_col}), 1) AS avg_acpl
            FROM games
            WHERE {eco_col} != ''
            GROUP BY {eco_col}, {color_col}
            HAVING COUNT(*) >= 3
            ORDER BY score_pct ASC, games DESC
            LIMIT 40
            """
        ).fetchall()
    ]

    crushed_by: list[dict[str, Any]] = []
    if opp_name_col != "NULL":
        crushed_by = [
            dict(r)
            for r in conn.execute(
                f"""
                SELECT
                    {opp_name_col} AS opponent,
                    COUNT(*) AS games,
                    ROUND(100.0 * AVG({score_col}), 1) AS score_pct,
                    ROUND(AVG({acpl_col}), 1) AS avg_acpl
                FROM games
                WHERE {opp_name_col} IS NOT NULL AND {opp_name_col} != ''
                GROUP BY {opp_name_col}
                HAVING COUNT(*) >= 5 AND AVG({score_col}) < 0.30
                ORDER BY score_pct ASC, games DESC
                LIMIT 25
                """
            ).fetchall()
        ]

    # Кривая прогресса по блокам по 50 партий
    all_ratings = [
        int(r[0])
        for r in conn.execute(
            f"SELECT {rating_col} FROM games WHERE {rating_col} IS NOT NULL ORDER BY {ts_col} ASC"
        ).fetchall()
    ]
    progress_blocks = []
    step = 50
    for idx in range(0, len(all_ratings), step):
        chunk = all_ratings[idx : idx + step]
        if chunk:
            progress_blocks.append({
                "block": f"#{idx // step + 1}",
                "games_end": idx + len(chunk),
                "avg_rating": round(sum(chunk) / len(chunk)),
                "end_rating": chunk[-1],
            })

    return {
        "openings": openings,
        "opponents": {"crushed_by": crushed_by},
        "progress": {"blocks": progress_blocks[-30:]},
        "coach": {
            "mantra": "Охотник атакует — но при +3.0 включай Бухгалтера и упрощай.",
            "rules": [
                "Пауза 3 секунды после каждого зевка или резкой смены оценки.",
                "При перевесе +3.0 и выше — размен ферзей и перевод в технический эндшпиль.",
                "Контроль хода 16–20 (Час X): не трать более 2 секунд на очевидные связки.",
            ],
        },
    }


def build_and_export(db_path: str | Path) -> dict[str, Any]:
    path = Path(db_path)
    with closing(_connect(path)) as conn:
        windows = {win: _compute_window_stats(conn, days) for win, days in WINDOWS_DAYS.items()}
        globals_blk = _build_globals(conn)
        deck = _build_deck(conn)

    ui_data = {
        "windows": windows,
        "globals": globals_blk,
        "deck": deck,
    }
    export_all(ui_data, path)
    return ui_data


if __name__ == "__main__":
    default_db = Path(__file__).resolve().parent.parent / "data" / "chess.db"
    build_and_export(default_db)