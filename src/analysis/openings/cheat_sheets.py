# ============================================================
# analysis/openings/cheat_sheets.py (v28.2)
# FIX: Разделение планов по цветам [Б]/[Ч] в SAN, динамический
#      выбор проблемных дебютов, реальные выводы из базы.
# ============================================================
import io
import os
from collections import Counter
from datetime import datetime
from analysis.common import _conn, REPORTS_DIR, PLAYER

try:
    import chess.pgn
    HAVE_CHESS = True
except ImportError:
    HAVE_CHESS = False


def report_opening_cheat_sheets():
    conn = _conn()
    cur = conn.cursor()

    # Базовые проблемные коды + топ-2 худших по винрейту с N >= 20
    base_targets = ["D00", "D02", "D10"]
    cur.execute("""
        SELECT substr(eco, 1, 3) AS eco3,
               COUNT(*) AS n,
               SUM(CASE WHEN won=1 THEN 1.0 WHEN draw=1 THEN 0.5 ELSE 0.0 END) / COUNT(*) * 100 AS wr
        FROM games
        WHERE is_lag=0 AND is_cheater=0 AND eco IS NOT NULL AND eco != ''
        GROUP BY eco3
        HAVING n >= 20
        ORDER BY wr ASC
        LIMIT 4
    """)
    for eco3, _, _ in cur.fetchall():
        if eco3 and eco3 not in base_targets:
            base_targets.append(eco3)

    path = os.path.join(REPORTS_DIR, "opening_cheat_sheets.txt")

    with open(path, "w", encoding="utf-8") as f:
        def w(line=""):
            print(line)
            f.write(line + "\n")

        w("=" * 60)
        w(f" 🧠 ШПАРГАЛКИ ПО ПРОБЛЕМНЫМ ДЕБЮТАМ ({', '.join(base_targets)})")
        w("=" * 60)
        w(f"Сформировано: {datetime.now().strftime('%Y-%m-%d %H:%M')}")
        w("💡 Цель: выучить первые 8–10 ходов в SAN, чтобы не тратить время в дебюте.")
        w()

        for eco in base_targets:
            cur.execute("""
                SELECT opening, COUNT(*) AS cnt
                FROM games
                WHERE is_lag=0 AND is_cheater=0 AND substr(eco, 1, 3) = ? AND opening IS NOT NULL
                GROUP BY opening ORDER BY cnt DESC LIMIT 1
            """, (eco,))
            op_row = cur.fetchone()
            op_name = op_row[0] if op_row and op_row[0] else eco

            w("=" * 60)
            w(f" ♟️ {eco} — {op_name}")
            w("=" * 60)

            # 1. Общая статистика
            cur.execute("""
                SELECT COUNT(*), SUM(won), SUM(draw), AVG(acpl), AVG(my_rating), AVG(opp_rating),
                       SUM(CASE WHEN reason='просрочка' THEN 1 ELSE 0 END)
                FROM games
                WHERE is_lag=0 AND is_cheater=0 AND substr(eco, 1, 3) = ?
            """, (eco,))
            n, wins, draws, acpl, my_r, opp_r, timeouts = cur.fetchone()

            if not n or n < 5:
                w(" ⚠️ Мало данных для анализа.")
                w()
                continue

            wins = wins or 0
            draws = draws or 0
            timeouts = timeouts or 0
            score = (wins + 0.5 * draws) / n * 100
            timeout_pct = timeouts / n * 100
            w(f" 📊 Партий: {n} | Винрейт: {score:.1f}% | ACPL: {acpl or 0:.1f} | Флаги: {timeout_pct:.1f}%")
            w(f"    Твой рейтинг: {my_r or 0:.0f} | Соперники: {opp_r or 0:.0f}")
            w()

            # 2. Где ты зеваешь (Номер хода)
            cur.execute("""
                SELECT b.move_num, COUNT(*), AVG(MIN(b.loss_cp, 1000))
                FROM blunders b JOIN games g ON g.url = b.game_url
                WHERE substr(g.eco, 1, 3) = ?
                  AND g.is_lag=0 AND g.is_cheater=0
                  AND b.is_my_blunder = 1 AND b.is_berserk = 0 AND b.is_instant = 0
                GROUP BY b.move_num
                ORDER BY COUNT(*) DESC
                LIMIT 5
            """, (eco,))
            blunders = cur.fetchall()
            if blunders:
                w(" 🚨 ТОП-5 ХОДОВ, ГДЕ ТЫ ЗЕВАЕШЬ (в этом дебюте):")
                for mn, cnt, loss in blunders:
                    w(f"    Ход {mn}: {cnt} раз (средняя потеря {loss:.0f} CP)")
                w()

            # 3. Планы по цветам в SAN
            cur.execute("""
                SELECT white, pgn FROM games
                WHERE is_lag=0 AND is_cheater=0
                  AND substr(eco, 1, 3) = ? AND pgn IS NOT NULL AND pgn != ''
                LIMIT 150
            """, (eco,))
            pgn_rows = cur.fetchall()

            moves_by_color = {
                "white": [Counter() for _ in range(8)],
                "black": [Counter() for _ in range(8)],
            }
            games_by_color = {"white": 0, "black": 0}

            if HAVE_CHESS:
                for white, pgn in pgn_rows:
                    try:
                        game = chess.pgn.read_game(io.StringIO(pgn))
                        if not game:
                            continue
                        is_w = (white or "").strip().lower() == PLAYER.strip().lower()
                        c_key = "white" if is_w else "black"
                        games_by_color[c_key] += 1
                        board = game.board()
                        for ply_idx, node in enumerate(game.mainline()):
                            if ply_idx >= 16:
                                break
                            san = board.san(node.move)
                            move_idx = ply_idx // 2
                            prefix = f"{move_idx + 1}." if ply_idx % 2 == 0 else f"{move_idx + 1}..."
                            moves_by_color[c_key][move_idx][f"{prefix}{san}"] += 1
                            board.push(node.move)
                    except Exception:
                        continue

            for c_key, label in [("white", "ЗА БЕЛЫХ"), ("black", "ЗА ЧЁРНЫХ")]:
                if games_by_color[c_key] < 3:
                    continue
                w(f" 📖 ПЛАН НА ПЕРВЫЕ 8 ХОДОВ ({label}, {games_by_color[c_key]} партий):")
                for idx, counter in enumerate(moves_by_color[c_key]):
                    if not counter:
                        continue
                    top_moves = counter.most_common(2)
                    moves_str = ", ".join([f"{m} ({c})" for m, c in top_moves])
                    w(f"    Ход {idx + 1}: {moves_str}")
                w()

            # 4. Рекомендации по фактическим данным
            w(" 🎯 РЕКОМЕНДАЦИЯ:")
            if blunders:
                peak_mn, peak_cnt, _ = blunders[0]
                w(f"    • Критический переход: ход {peak_mn} ({peak_cnt} ошибок) — притормози на 0.3 сек и проверь тактику.")
            if timeout_pct > 28:
                w(f"    • Доля флагов {timeout_pct:.0f}% — первые 8 ходов играй по шпаргалке быстрее 0.6 сек/ход.")
            if score < 43:
                w(f"    • Низкий винрейт ({score:.1f}%) — избегай ранних разменных упрощений в пользу соперника и развивай фигуры перед атакой.")
            w()

    conn.close()
    print(f"\n✅ {path}")