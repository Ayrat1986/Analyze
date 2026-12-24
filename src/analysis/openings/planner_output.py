# File: src/analysis/openings/planner_output.py
# Repo: Ayrat1986/Analyze
# Version: v29.3
# Date: 2026-12-24
# Изменения v29.3:
#  - run_opening_planner(user_id, time_class) — фильтр по пользователю и контролю.
#  - analyze_opening вызывается с user_id/time_class.
#  - player берётся через get_player_for_user(user_id).
# ============================================================
import os
import sqlite3
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed

from analysis.common import report_context
from .common import (
    OWNER_USER_ID,
    DEFAULT_TIME_CLASS,
    active_scope,
    get_player_for_user,
    REPORTS_DIR,
    _uci_to_san,
)
from .planner import (
    FenCache, EnginePool, analyze_opening, load_codex_rules,
    STOCKFISH_PATH, STOCKFISH_CACHE, DB_FILE, NUM_ENGINES, NUM_WORKERS,
)
from .advice import get_main_issue, build_summary

try:
    from tqdm import tqdm
    HAVE_TQDM = True
except ImportError:
    HAVE_TQDM = False

TRAINING_DIR = os.path.join(REPORTS_DIR, "opening_training")
MAJOR_MIN_GAMES = 25
GENERIC_PATTERNS = {"blunder", "mistake", "inaccuracy", "positional", "unknown", "", None}


def _extract_distinct_branches(tree, min_games=5, min_plies=4, top_k=3):
    """Оставляет конкретные непересекающиеся ветки от 2+ полных ходов."""
    if not tree:
        return []
    candidates = [
        (k, v) for k, v in tree.items()
        if v["n"] >= min_games and len(k.split()) >= min_plies
    ]
    candidates.sort(key=lambda x: (-len(x[0].split()), -x[1]["n"]))
    selected = []
    for key, stats in candidates:
        is_prefix = any(
            ext_key.startswith(key + " ") and (stats["n"] - ext_stats["n"]) < 5
            for ext_key, ext_stats in selected
        )
        if not is_prefix:
            selected.append((key, stats))

    selected.sort(key=lambda x: -x[1]["n"])
    return selected[:top_k]


def _dominant_color_label(r):
    by_color = r.get("by_color") or []
    if not by_color:
        return "-"
    top = max(by_color, key=lambda x: x[1])
    return f"{top[0]} ({top[1]})"


def run_opening_planner(
    user_id: int = OWNER_USER_ID,
    time_class: str = DEFAULT_TIME_CLASS,
):
    player = get_player_for_user(user_id)
    if not player:
        print(f"⚠️ Для user_id={user_id} не найден username — planner пропущен.")
        return

    from . import planner as P

    P.FEN_CACHE = FenCache(STOCKFISH_CACHE)
    if os.path.exists(STOCKFISH_PATH):
        P.ENGINE_POOL = EnginePool(NUM_ENGINES)
        print(f"✅ Stockfish: {len(P.ENGINE_POOL.engines)} копий")
    else:
        P.ENGINE_POOL = None
        print("⚠️ Stockfish отключён")

    clause, scope_params = active_scope(user_id, time_class)
    conn = sqlite3.connect(DB_FILE)
    codex_rules = load_codex_rules()
    cur = conn.cursor()
    cur.execute(
        f"""
        SELECT substr(eco, 1, 3) as eco3, COUNT(*) as cnt
        FROM games WHERE is_lag=0 AND is_cheater=0 AND eco IS NOT NULL AND {clause}
        GROUP BY eco3 HAVING cnt >= 10 ORDER BY cnt DESC
        """,
        scope_params,
    )
    ecos = [r[0] for r in cur.fetchall()]
    conn.close()

    if not ecos:
        print(f"❌ Нет дебютов с >= 10 партиями (user_id={user_id}, tc={time_class}).")
        return

    results = []
    print(f"🚀 Параллельный анализ ({NUM_WORKERS} потоков, user_id={user_id}, tc={time_class})...")
    try:
        with ThreadPoolExecutor(max_workers=NUM_WORKERS) as executor:
            futures = {
                executor.submit(
                    analyze_opening, eco, codex_rules, None, user_id, time_class
                ): eco
                for eco in ecos
            }
            iterator = as_completed(futures)
            if HAVE_TQDM:
                iterator = tqdm(iterator, total=len(ecos), desc="Дебюты")
            for future in iterator:
                eco = futures[future]
                try:
                    r = future.result()
                    if r:
                        results.append(r)
                except Exception as e:
                    print(f"  ❌ {eco}: {e}")
    except KeyboardInterrupt:
        print("\n⚠️ Прервано пользователем")
    finally:
        if P.ENGINE_POOL:
            P.ENGINE_POOL.close()
            print("🔒 Stockfish закрыт")
        if P.FEN_CACHE:
            P.FEN_CACHE.save()

    results.sort(key=lambda x: -x["total"])
    os.makedirs(TRAINING_DIR, exist_ok=True)

    major_results = [r for r in results if r["total"] >= MAJOR_MIN_GAMES]
    minor_results = [r for r in results if r["total"] < MAJOR_MIN_GAMES]

    with report_context("opening_planner") as w:
        w.w_separator(title="🎯 OPENING PLANNER v5.2 — СВОДНЫЙ ОТЧЁТ")
        w.w(f"Дата: {datetime.now().strftime('%Y-%m-%d %H:%M')} | Игрок: {player} | "
            f"user_id={user_id} | tc={time_class}")
        w.w(f"Дебютов (N≥10): {len(results)} | FEN-кэш: {len(P.FEN_CACHE.data) if P.FEN_CACHE else 0}")
        w.w("")

        w.w("📊 СВОДНАЯ ТАБЛИЦА ДЕБЮТОВ (отсортировано по объёму партий):")
        header = (
            f"{'ECO':<5} | {'Цвет (осн.)':<13} | {'Партий':>6} | {'Очки%':>6} | "
            f"{'ACPL (Д/М/Э)':<13} | {'Слив +3':>7} | {'Цейтнот':>7} | {'Главная проблема'}"
        )
        w.w(header)
        w.w("-" * 112)
        for r in results:
            sliv = r.get("sliv") or (0, 0)
            sliv_str = f"{sliv[1]/sliv[0]*100:.0f}%" if sliv[0] else "-"
            acpl_str = f"{r['acpl_op']:.0f}/{r['acpl_mid']:.0f}/{r['acpl_end']:.0f}"
            w.w(
                f"{r['eco']:<5} | {_dominant_color_label(r):<13} | {r['total']:>6} | "
                f"{r['winrate']:>5.1f}% | {acpl_str:<13} | {sliv_str:>7} | "
                f"{r['timeout_pct']:>6.1f}% | {get_main_issue(r)}"
            )
        w.w("")

        w.w(f"🔍 РАЗБОР МАССОВЫХ ДЕБЮТОВ (N ≥ {MAJOR_MIN_GAMES}):")
        w.w("")

        for r in major_results:
            color_parts = []
            for c_name, c_cnt, c_pts, _ in (r.get("by_color") or []):
                short_c = "Б" if c_name == "Белые" else "Ч"
                c_wr = (c_pts or 0) / c_cnt * 100 if c_cnt else 0
                color_parts.append(f"{short_c}:{c_cnt}п/{c_wr:.0f}%")
            color_str = ", ".join(color_parts) if color_parts else "-"

            sliv = r.get("sliv") or (0, 0)
            sliv_pct = (sliv[1] / sliv[0] * 100) if sliv[0] else 0

            w.w(
                f"=== {r['eco']} | {r['total']}п ({color_str}) | Очки: {r['winrate']:.1f}% | "
                f"ACPL: {r['acpl_op']:.0f}/{r['acpl_mid']:.0f}/{r['acpl_end']:.0f} | "
                f"Eval: {r['eval_after_opening']:+.1f} | Слив +3: {sliv_pct:.0f}% | "
                f"Цейтнот: {r['timeout_pct']:.0f}% ==="
            )

            for c_name, c_cnt, _, _ in (r.get("by_color") or []):
                if c_cnt < 10:
                    continue
                tree = r.get("tree_white") if c_name == "Белые" else r.get("tree_black")
                branches = _extract_distinct_branches(tree, min_games=5, min_plies=4, top_k=3)
                if branches:
                    short_c = "Б" if c_name == "Белые" else "Ч"
                    b_fmt = " | ".join(
                        f"{k} ({st['n']}п, {st['w']/st['n']*100:.0f}%)"
                        for k, st in branches
                    )
                    w.w(f"• Ветки ({short_c}): {b_fmt}")

            if r.get("killer_line"):
                k_line, k_cnt = r["killer_line"]
                if k_cnt >= 3:
                    san_k = _uci_to_san(k_line, max_moves=12, numbered=True)
                    w.w(f"• Линия-убийца: {san_k} ({k_cnt} зевков)")

            if r.get("sliv_lines"):
                s_line, s_tot, s_lost = r["sliv_lines"][0]
                if s_tot >= 3 and s_lost >= 2:
                    san_s = _uci_to_san(s_line, max_moves=12, numbered=True)
                    w.w(f"• Слив +3.0: {san_s} ({s_lost}/{s_tot}, {s_lost/s_tot*100:.0f}%)")

            leak_parts = []
            if r.get("vulnerability_window"):
                total_bl = sum(x[1] for x in r["vulnerability_window"])
                worst_win, worst_cnt = max(r["vulnerability_window"], key=lambda x: x[1])
                leak_parts.append(f"окно {worst_win} ({worst_cnt} из {total_bl} зевков)")
            for rng, cnt, pts_r, _ in (r.get("by_rating") or []):
                if cnt >= 5:
                    wr_r = (pts_r or 0) / cnt * 100
                    if wr_r < 42:
                        leak_parts.append(f"против {rng}: {wr_r:.0f}% очков ({pts_r or 0:.1f}/{cnt})")
            if leak_parts:
                w.w(f"• Где сыпется: {' | '.join(leak_parts)}")

            if r.get("patterns"):
                specific = [
                    p for p in r["patterns"]
                    if p[0] not in GENERIC_PATTERNS and (p[2] or 0) < 70.0
                ][:3]
                if specific:
                    p_str = ", ".join(
                        f"{tag} — {cnt} (Очки {wr or 0:.0f}%)" for tag, cnt, wr in specific
                    )
                    w.w(f"• Критичные ошибки: {p_str}")

            if r.get("bad_positions"):
                w.w("• Топ-3 позиции (по 1 на партию):")
                for i, pos in enumerate(r["bad_positions"][:3], 1):
                    played_txt = f", ход {pos['played_move']}" if pos.get("played_move") else ""
                    best_txt = f", лучше {pos['best_move']}" if pos.get("best_move") else ""
                    fen_slug = pos["fen"].replace(" ", "_")
                    w.w(
                        f"  {i}. Ход {pos['move_num']} (-{pos['loss_cp']} CP{played_txt}{best_txt}): "
                        f"https://lichess.org/analysis/standard/{fen_slug}"
                    )
            w.w("")

        if minor_results:
            w.w(f"📎 МАЛАЯ ВЫБОРКА (10–{MAJOR_MIN_GAMES - 1} партий — справочно):")
            for r in minor_results:
                sliv = r.get("sliv") or (0, 0)
                sliv_pct = f"{sliv[1]/sliv[0]*100:.0f}%" if sliv[0] else "-"
                w.w(
                    f"  {r['eco']:<4} ({r['total']}п) | Очки {r['winrate']:>5.1f}% | "
                    f"ACPL {r['acpl_op']:.0f}/{r['acpl_mid']:.0f}/{r['acpl_end']:.0f} | "
                    f"Слив {sliv_pct} | Цейтнот {r['timeout_pct']:.0f}%"
                )

        for r in results:
            if r.get("bad_positions"):
                hw_file = os.path.join(TRAINING_DIR, f"{r['eco']}.txt")
                with open(hw_file, "w", encoding="utf-8") as hw:
                    hw.write(f"# Домашняя работа: {r['eco']} ({r['total']} партий, Очки {r['winrate']:.1f}%)\n")
                    hw.write(f"# Игрок: {player} | user_id={user_id} | tc={time_class}\n")
                    hw.write(f"# ACPL: деб {r['acpl_op']:.0f} / мит {r['acpl_mid']:.0f} / энд {r['acpl_end']:.0f}\n")
                    if r.get("killer_line"):
                        line, cnt = r["killer_line"]
                        san_line = _uci_to_san(line, max_moves=14, numbered=True)
                        hw.write(f"# Линия-убийца: {san_line} ({cnt} зевков)\n")
                    hw.write("\n")
                    for i, pos in enumerate(r["bad_positions"][:3], 1):
                        played_txt = f" | Твой ход: {pos['played_move']}" if pos.get("played_move") else ""
                        best_txt = f" | Лучший: {pos['best_move']}" if pos.get("best_move") else ""
                        fen_slug = pos["fen"].replace(" ", "_")
                        hw.write(f"# Позиция {i}: Ход {pos['move_num']}, потеря {pos['loss_cp']} CP{played_txt}{best_txt}\n")
                        hw.write(f"Партия: {pos['url']}\n")
                        hw.write(f"Разбор: https://lichess.org/analysis/standard/{fen_slug}\n\n")

        w.w(build_summary(results))

    print(f"\n✅ Planner: {os.path.join(REPORTS_DIR, 'opening_planner.txt')}")
    print(f"✅ Домашняя работа: {TRAINING_DIR}/")
    if P.FEN_CACHE:
        print(f"✅ FEN-кэш: {STOCKFISH_CACHE} ({len(P.FEN_CACHE.data)} позиций)")