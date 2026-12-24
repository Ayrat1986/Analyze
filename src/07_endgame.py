# File: src/07_endgame.py
# Repo: Ayrat1986/Analyze
# Version: v29.0
# Date: 2026-12-24
# Изменения v29.0:
#  - Мультипользовательские фильтры: --user-id, --time-class; все SQL через scope_where.
#  - Joins blunders↔games по составному FK (g.url = b.game_url AND g.user_id = b.user_id).
#  - PLAYER заменён на get_player_for_user(user_id) в _is_player_white.
#  - Логика отчётов и тексты не изменены.
# ============================================================
import argparse
import io
import json
import os
import sqlite3

import _common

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

try:
    import chess
    import chess.pgn
    HAVE_CHESS = True
except ImportError:
    HAVE_CHESS = False
    print("⚠️ python-chess не установлен — часть отчётов будет пропущена.")

DB_FILE = str(_common.BASE_DIR / "data" / "chess.db")
REPORTS_DIR = str(_common.REPORTS_DIR)
TRAINING_DIR = os.path.join(REPORTS_DIR, "training")
PLAYER = _common.CONFIG.get("player", "")

os.makedirs(REPORTS_DIR, exist_ok=True)
os.makedirs(TRAINING_DIR, exist_ok=True)


def _conn():
    return sqlite3.connect(DB_FILE)


def _player_for(user_id: int) -> str:
    try:
        u = _common.get_user_by_id(int(user_id))
        if u and u.get("username"):
            return str(u["username"])
    except Exception:
        pass
    return PLAYER or ""


def _is_player_white(white: str, player: str) -> bool:
    return (white or "").strip().lower() == (player or "").strip().lower()


def _load_clocks_evals(url, clocks_raw, evals_raw):
    try:
        clocks = json.loads(clocks_raw) if clocks_raw else []
        evals = json.loads(evals_raw) if evals_raw else []
        return clocks, evals
    except Exception:
        return [], []


# ============================================================
# 1. ENDGAME SKILLS — техника эндшпиля
# ============================================================
def report_endgame_skills(user_id: int = OWNER_USER_ID, time_class: str = DEFAULT_TIME_CLASS):
    tc = validate_time_class(time_class)
    clause, scope_params = scope_where(user_id, tc)
    clause_g, scope_params_g = scope_where(user_id, tc, alias="g")
    player = _player_for(user_id)

    conn = _conn()
    cur = conn.cursor()
    path = os.path.join(REPORTS_DIR, "endgame_skills.txt")
    with open(path, "w", encoding="utf-8") as f:
        def w(line=""):
            print(line)
            f.write(line + "\n")

        w("=" * 60)
        w(" ЭНДШПИЛЬНАЯ ТЕХНИКА")
        w("=" * 60)
        w(f"Игрок: {player or '—'} | user_id={user_id} | time_class={tc}")
        w()

        # --- Секция 1: общая точность в эндшпиле (ходы > 30) ---
        cur.execute(
            f"""
            SELECT
                COUNT(*),
                SUM(CASE WHEN won=1 THEN 1 ELSE 0 END),
                SUM(CASE WHEN won=0 THEN 1 ELSE 0 END),
                ROUND(AVG(acpl_endgame), 1),
                ROUND(AVG(CASE WHEN won=1 THEN acpl_endgame END), 1),
                ROUND(AVG(CASE WHEN won=0 THEN acpl_endgame END), 1)
            FROM games
            WHERE is_lag=0 AND is_cheater=0 AND game_length >= 60 AND acpl_endgame > 0 AND {clause}
            """,
            scope_params,
        )
        total, wins, losses, avg_all, avg_win, avg_loss = cur.fetchone()
        total = total or 0
        wins = wins or 0
        losses = losses or 0
        avg_all = avg_all or 0
        avg_win = avg_win or 0
        avg_loss = avg_loss or 0

        w(f"Партий с эндшпилем (≥ 30 полных ходов / ≥ 60 полуходов): {total}")
        w(f"  Побед: {wins} | Поражений: {losses}")
        w(f"  ACPL эндшпиля (все):       {avg_all:.0f} CP")
        w(f"  ACPL эндшпиля (победы):    {avg_win:.0f} CP")
        w(f"  ACPL эндшпиля (поражения): {avg_loss:.0f} CP")
        if avg_win > 0:
            w(f"  ⚠️ Разница win/loss:       {avg_loss - avg_win:+.0f} CP")
        w()

        # --- Секция 2: слив в эндшпиле ---
        cur.execute(
            f"""
            SELECT COUNT(*) FROM games
            WHERE is_lag=0 AND is_cheater=0
              AND game_length >= 60 AND eval_final > 0 AND won=0 AND {clause}
            """,
            scope_params,
        )
        sliv = cur.fetchone()[0] or 0
        cur.execute(
            f"""
            SELECT COUNT(*) FROM games
            WHERE is_lag=0 AND is_cheater=0
              AND game_length >= 60 AND eval_final > 0 AND {clause}
            """,
            scope_params,
        )
        total_finish = cur.fetchone()[0] or 0
        if total_finish > 0:
            w("📊 СЛИТЫЕ В ЭНДШПИЛЕ:")
            w(f"  Всего с eval_final > 0: {total_finish}")
            w(f"  Из них проиграно:      {sliv} ({sliv/total_finish*100:.1f}%)")
            w()

        # --- Секция 3: паттерны зевков в эндшпиле ---
        cur.execute(
            f"""
            SELECT b.pattern_tag, COUNT(*), ROUND(AVG(b.loss_cp))
            FROM blunders b JOIN games g ON g.url=b.game_url AND g.user_id=b.user_id
            WHERE g.is_lag=0 AND g.is_cheater=0
              AND b.is_berserk=0 AND b.is_instant=0 AND b.is_my_blunder=1
              AND b.move_num > 30 AND {clause_g}
            GROUP BY b.pattern_tag ORDER BY COUNT(*) DESC
            """,
            scope_params_g,
        )
        pats = cur.fetchall()
        if pats:
            w("📊 ПАТТЕРНЫ ЗЕВКОВ В ЭНДШПИЛЕ:")
            tot = sum(p[1] for p in pats) or 1
            for tag, cnt, avg_loss in pats[:10]:
                w(f"  {tag:<25} {cnt:>4} ({cnt/tot*100:.1f}%) ср. {avg_loss:.0f} CP")
            w()

        # --- Секция 4: время на зевок в эндшпиле ---
        cur.execute(
            f"""
            SELECT
                ROUND(AVG(CASE WHEN g.won=1 AND b.time_spent > 0 THEN b.time_spent END), 2),
                ROUND(AVG(CASE WHEN g.won=0 AND g.draw=0 AND b.time_spent > 0 THEN b.time_spent END), 2)
            FROM blunders b JOIN games g ON g.url=b.game_url AND g.user_id=b.user_id
            WHERE b.move_num > 30 AND b.is_my_blunder=1
              AND g.is_lag=0 AND g.is_cheater=0 AND {clause_g}
            """,
            scope_params_g,
        )
        tw, tl = cur.fetchone()
        tw = tw or 0
        tl = tl or 0
        if tw or tl:
            w("📊 ВРЕМЯ НА ЗЕВОК В ЭНДШПИЛЕ:")
            w(f"  В победах (когда зевнул):    {tw:.2f} сек")
            w(f"  В поражениях (когда зевнул): {tl:.2f} сек")
            w()

        # --- Секция 5: топ-5 худших эндшпилей ---
        w("📊 ТОП-5 ХУДШИХ ПАРТИЙ ПО ЭНДШПИЛЮ:")
        cur.execute(
            f"""
            SELECT white, black, won, acpl_endgame, url
            FROM games
            WHERE is_lag=0 AND is_cheater=0 AND game_length >= 60 AND acpl_endgame > 0 AND {clause}
            ORDER BY acpl_endgame DESC LIMIT 5
            """,
            scope_params,
        )
        for wh, bl, won, acpl_e, url in cur.fetchall():
            res = "победа" if won else ("ничья" if True else "поражение")
            w(f"  {wh[:15]:<17} vs {bl[:15]:<17} | ACPL {acpl_e:.0f} | {res}")
        w()

        # --- Секция 6: разбивка по reason в победах ---
        w("📊 ACPL ЭНДШПИЛЯ В ПОБЕДАХ (разбивка по окончанию):")
        cur.execute(
            f"""
            SELECT reason, COUNT(*) as n, AVG(acpl_endgame) as avg_acpl
            FROM games
            WHERE is_lag=0 AND is_cheater=0 AND won=1 AND acpl_endgame IS NOT NULL AND acpl_endgame > 0
              AND {clause}
            GROUP BY reason
            ORDER BY n DESC
            """,
            scope_params,
        )
        rows = cur.fetchall()

        total_acpl_sum = 0.0
        total_n = 0
        flag_acpl = None
        flag_n = 0

        if rows:
            for reason, n, avg_acpl in rows:
                if avg_acpl is None:
                    continue
                total_acpl_sum += avg_acpl * n
                total_n += n

                if "просроч" in str(reason).lower() or "time" in str(reason).lower():
                    flag_acpl = avg_acpl
                    flag_n = n
                    w(f"  • 🚩 {reason:<15} : {n:>4} партий, ACPL {avg_acpl:.1f}  ← стратегия флага")
                else:
                    w(f"  •    {reason:<15} : {n:>4} партий, ACPL {avg_acpl:.1f}")

            if total_n > 0:
                w(f"  ➡️ Средний ACPL в победах (все): {total_acpl_sum / total_n:.1f}")
        w()

        w("🎯 ВЕРДИКТ:")
        if avg_all > 70:
            w(f"  ⚠️ Общий ACPL эндшпиля {avg_all:.0f} — есть резерв за счёт исключения зевков в концовке.")
        elif avg_all > 60:
            w(f"  ➡️ Общий ACPL эндшпиля {avg_all:.0f} — средний уровень.")
        else:
            w(f"  ✅ Общий ACPL эндшпиля {avg_all:.0f} — уверенная техника.")

        if flag_acpl and total_n > 0 and (total_n - flag_n) > 0:
            non_flag_sum = total_acpl_sum - (flag_acpl * flag_n)
            non_flag_n = total_n - flag_n
            real_acpl = non_flag_sum / non_flag_n
            w(f"  ℹ️ В {flag_n} победах по флагу ACPL равен {flag_acpl:.1f} (игра на время, не ошибка техники).")
            w(f"  ✅ Чистый ACPL эндшпиля в победах без флага — {real_acpl:.1f}.")

        if total_finish and sliv / total_finish > 0.3:
            w(f"  ⚠️ Сливаешь {sliv/total_finish*100:.0f}% выигранных эндшпилей — включай правило Бухгалтера (упрощение).")

    conn.close()
    print(f"\n✅ {path}")


# ============================================================
# 2. ENDGAME TRAINER — реальные FEN-позиции ошибок в эндшпиле
# ============================================================
def report_endgame_trainer(user_id: int = OWNER_USER_ID, time_class: str = DEFAULT_TIME_CLASS):
    if not HAVE_CHESS:
        print("⚠️ endgame_trainer пропущен: нет python-chess")
        return
    tc = validate_time_class(time_class)
    clause_g, scope_params_g = scope_where(user_id, tc, alias="g")
    player = _player_for(user_id)

    conn = _conn()
    cur = conn.cursor()

    cur.execute("PRAGMA table_info(blunders)")
    blunder_cols = {row[1] for row in cur.fetchall()}
    has_uci = ("played_uci" in blunder_cols and "best_uci" in blunder_cols)
    has_tag = ("pattern_tag" in blunder_cols)

    select_extra = ""
    if has_uci:
        select_extra += ", b.played_uci, b.best_uci"
    if has_tag:
        select_extra += ", b.pattern_tag"

    cur.execute(
        f"""
        SELECT g.url, g.white, g.black, g.won, g.pgn, g.acpl_endgame,
               b.move_num, b.loss_cp{select_extra}
        FROM blunders b
        JOIN games g ON g.url = b.game_url AND g.user_id = b.user_id
        WHERE g.is_lag = 0 AND g.is_cheater = 0
          AND b.is_my_blunder = 1
          AND b.move_num > 30
          AND b.loss_cp >= 150
          AND g.pgn IS NOT NULL AND g.pgn != ''
          AND (g.reason NOT LIKE '%просроч%' AND g.reason NOT LIKE '%time%')
          AND {clause_g}
        ORDER BY g.end_time DESC, b.loss_cp DESC
        LIMIT 120
        """,
        scope_params_g,
    )
    rows = cur.fetchall()

    positions = []
    seen_games = set()

    for row in rows:
        url, white, black, won, pgn, acpl_endgame, target_move, loss_cp = row[:8]
        if url in seen_games:
            continue

        idx = 8
        played_uci, best_uci, pattern_tag = "", "", ""
        if has_uci:
            played_uci, best_uci = row[idx] or "", row[idx + 1] or ""
            idx += 2
        if has_tag:
            pattern_tag = row[idx] or ""

        try:
            game = chess.pgn.read_game(io.StringIO(pgn))
            if not game:
                continue
        except Exception:
            continue

        is_white = _is_player_white(white, player)
        target_turn = chess.WHITE if is_white else chess.BLACK
        board = game.board()

        for node in game.mainline():
            if board.fullmove_number == target_move and board.turn == target_turn:
                if played_uci and played_uci == best_uci:
                    break
                played_san = played_uci
                best_san = best_uci
                try:
                    if played_uci:
                        m_p = chess.Move.from_uci(played_uci)
                        if m_p in board.legal_moves:
                            played_san = board.san(m_p)
                    if best_uci:
                        m_b = chess.Move.from_uci(best_uci)
                        if m_b in board.legal_moves:
                            best_san = board.san(m_b)
                except Exception:
                    pass

                if str(played_san).endswith("#"):
                    break

                positions.append({
                    "url": url,
                    "move_num": target_move,
                    "color": "Белые" if is_white else "Чёрные",
                    "fen": board.fen(),
                    "white": white,
                    "black": black,
                    "won": won,
                    "acpl_endgame": acpl_endgame or 0,
                    "loss_cp": min(int(loss_cp or 0), 1000),
                    "played": played_san,
                    "best": best_san,
                    "tag": pattern_tag,
                })
                seen_games.add(url)
                break
            board.push(node.move)

        if len(positions) >= 25:
            break

    csv_path = os.path.join(TRAINING_DIR, "endgame_positions.csv")
    with open(csv_path, "w", encoding="utf-8") as f:
        f.write("url,move_num,color,fen,played,best,loss_cp,acpl_endgame\n")
        for p in positions:
            f.write(
                f"{p['url']},{p['move_num']},{p['color']},{p['fen']},"
                f"{p['played']},{p['best']},{p['loss_cp']},{p['acpl_endgame']}\n"
            )
    print(f"✅ {csv_path}")

    txt_path = os.path.join(REPORTS_DIR, "endgame_trainer.txt")
    with open(txt_path, "w", encoding="utf-8") as f:
        def w(line=""):
            print(line)
            f.write(line + "\n")

        w("=" * 60)
        w(" 🛡️ ТРЕНАЖЕР ЭНДШПИЛЯ (позиции реальных ошибок > 30 хода)")
        w("=" * 60)
        w(f"Игрок: {player or '—'} | user_id={user_id} | time_class={tc}")
        w()
        w(f"Найдено позиций: {len(positions)}")
        w("Загрузи FEN в Lichess Analysis и найди лучший ход за свой цвет.")
        w()
        for i, p in enumerate(positions[:20], 1):
            tag_info = f" | {p['tag']}" if p["tag"] else ""
            w(
                f"#{i}. {p['white']} vs {p['black']} "
                f"(ход {p['move_num']}, {p['color']}, потеря {p['loss_cp']} CP{tag_info})"
            )
            w(f"    FEN: {p['fen']}")
            if p["played"] or p["best"]:
                w(f"    Сыграно: {p['played'] or '—'} | Лучше: {p['best'] or '—'}")
            w()

    links_path = os.path.join(TRAINING_DIR, "endgame_lichess_links.txt")
    with open(links_path, "w", encoding="utf-8") as f:
        for p in positions[:20]:
            fen_encoded = p["fen"].replace(" ", "_")
            f.write(f"https://lichess.org/analysis/standard/{fen_encoded}\n")
    print(f"✅ {links_path}")
    conn.close()
    print(f"\n✅ {txt_path}")


# ============================================================
# 3. BERSERK ZONE — матрица дефицита времени (<10с / <5с) × рейтинг
# ============================================================
def report_berserk_zone(user_id: int = OWNER_USER_ID, time_class: str = DEFAULT_TIME_CLASS):
    tc = validate_time_class(time_class)
    clause, scope_params = scope_where(user_id, tc)
    player = _player_for(user_id)

    conn = _conn()
    cur = conn.cursor()
    path = os.path.join(REPORTS_DIR, "berserk_zone.txt")

    cur.execute(
        f"""
        SELECT url, white, black, won, draw, reason, clocks, end_berserk, opp_rating
        FROM games
        WHERE is_cheater=0 AND is_lag=0
          AND clocks IS NOT NULL AND clocks != '[]' AND {clause}
        """,
        scope_params,
    )
    games = cur.fetchall()

    rating_labels = ["< 2500", "2500-2599", "2600-2699", "2700+"]

    time_labels_10 = ["rich_10", "poor_10", "both_low_10"]
    time_names_10 = {
        "rich_10": "У меня >10, у сопер. <10",
        "poor_10": "У меня <10, у сопер. >10",
        "both_low_10": "У обоих <10",
    }
    matrix_10 = {t: {r: {"n": 0, "w": 0} for r in rating_labels} for t in time_labels_10}
    stats_by_time_10 = {t: {"n": 0, "w": 0} for t in time_labels_10}
    stats_by_rating_10 = {r: {"n": 0, "w": 0} for r in rating_labels}
    total_zone_10 = 0

    time_labels_5 = ["rich_5", "poor_5", "both_low_5"]
    time_names_5 = {
        "rich_5": "У меня >5, у сопер. <5",
        "poor_5": "У меня <5, у сопер. >5",
        "both_low_5": "У обоих <5",
    }
    matrix_5 = {t: {r: {"n": 0, "w": 0} for r in rating_labels} for t in time_labels_5}
    stats_by_time_5 = {t: {"n": 0, "w": 0} for t in time_labels_5}
    stats_by_rating_5 = {r: {"n": 0, "w": 0} for r in rating_labels}
    total_zone_5 = 0

    for row in games:
        url, white, black, won, draw, reason, clocks_raw, end_berserk, opp_rating = row
        try:
            clocks = json.loads(clocks_raw)
        except Exception:
            continue
        if not clocks:
            continue
        player_is_white = _is_player_white(white, player)
        r = opp_rating or 0
        if r < 2500:
            r_cat = "< 2500"
        elif r < 2600:
            r_cat = "2500-2599"
        elif r < 2700:
            r_cat = "2600-2699"
        else:
            r_cat = "2700+"

        for i in range(1, len(clocks)):
            if i % 2 == 0:
                w_time = clocks[i]
                b_time = clocks[i - 1] if i > 0 else 60.0
            else:
                w_time = clocks[i - 1] if i > 0 else 60.0
                b_time = clocks[i]
            if w_time < 10.0 or b_time < 10.0:
                my_t = w_time if player_is_white else b_time
                opp_t = b_time if player_is_white else w_time
                if my_t > 10.0 and opp_t < 10.0:
                    t_cat = "rich_10"
                elif my_t < 10.0 and opp_t > 10.0:
                    t_cat = "poor_10"
                else:
                    t_cat = "both_low_10"
                matrix_10[t_cat][r_cat]["n"] += 1
                if won:
                    matrix_10[t_cat][r_cat]["w"] += 1
                stats_by_time_10[t_cat]["n"] += 1
                stats_by_rating_10[r_cat]["n"] += 1
                if won:
                    stats_by_time_10[t_cat]["w"] += 1
                    stats_by_rating_10[r_cat]["w"] += 1
                total_zone_10 += 1
                break

        for i in range(1, len(clocks)):
            if i % 2 == 0:
                w_time = clocks[i]
                b_time = clocks[i - 1] if i > 0 else 60.0
            else:
                w_time = clocks[i - 1] if i > 0 else 60.0
                b_time = clocks[i]
            if w_time < 5.0 or b_time < 5.0:
                my_t = w_time if player_is_white else b_time
                opp_t = b_time if player_is_white else w_time
                if my_t > 5.0 and opp_t < 5.0:
                    t_cat = "rich_5"
                elif my_t < 5.0 and opp_t > 5.0:
                    t_cat = "poor_5"
                else:
                    t_cat = "both_low_5"
                matrix_5[t_cat][r_cat]["n"] += 1
                if won:
                    matrix_5[t_cat][r_cat]["w"] += 1
                stats_by_time_5[t_cat]["n"] += 1
                stats_by_rating_5[r_cat]["n"] += 1
                if won:
                    stats_by_time_5[t_cat]["w"] += 1
                    stats_by_rating_5[r_cat]["w"] += 1
                total_zone_5 += 1
                break

    with open(path, "w", encoding="utf-8") as f:
        f.write("=" * 60 + f"\n ЗОНА ЦЕЙТНОТА И ФЛАГОВ (<10с / <5с) | user_id={user_id} | tc={tc}\n" + "=" * 60 + "\n\n")
        f.write(f"📊 [ПОРОГ 10 СЕКУНД] Всего партий: {total_zone_10}\n")
        if total_zone_10 > 0:
            for t in time_labels_10:
                d = stats_by_time_10[t]
                if d["n"] > 0:
                    f.write(f"  {time_names_10[t]}: {d['n']} партий, винрейт {d['w']/d['n']*100:.1f}%\n")
            f.write("\nПО РЕЙТИНГУ:\n")
            for r in rating_labels:
                d = stats_by_rating_10[r]
                if d["n"] > 0:
                    f.write(f"  {r}: {d['n']} партий, винрейт {d['w']/d['n']*100:.1f}%\n")
            f.write("\nКРОСС-ТАБЛИЦА:\n")
            f.write(f"  {'Время':<25} " + " ".join([f"{r:<12}" for r in rating_labels]) + "\n")
            f.write(f"  {'-'*25} " + " ".join([f"{'-'*12}" for _ in rating_labels]) + "\n")
            for t in time_labels_10:
                line = f"  {time_names_10[t]:<25} "
                for r in rating_labels:
                    d = matrix_10[t][r]
                    line += (f"{d['w']/d['n']*100:>5.1f}% ({d['n']:>3}) "
                             if d["n"] > 0 else f"{'—':>12} ")
                f.write(line + "\n")
        f.write("\n\n")

        f.write(f"📊 [ПОРОГ 5 СЕКУНД] Всего партий: {total_zone_5}\n")
        if total_zone_5 > 0:
            for t in time_labels_5:
                d = stats_by_time_5[t]
                if d["n"] > 0:
                    f.write(f"  {time_names_5[t]}: {d['n']} партий, винрейт {d['w']/d['n']*100:.1f}%\n")
            f.write("\nПО РЕЙТИНГУ:\n")
            for r in rating_labels:
                d = stats_by_rating_5[r]
                if d["n"] > 0:
                    f.write(f"  {r}: {d['n']} партий, винрейт {d['w']/d['n']*100:.1f}%\n")
            f.write("\nКРОСС-ТАБЛИЦА:\n")
            f.write(f"  {'Время':<25} " + " ".join([f"{r:<12}" for r in rating_labels]) + "\n")
            f.write(f"  {'-'*25} " + " ".join([f"{'-'*12}" for _ in rating_labels]) + "\n")
            for t in time_labels_5:
                line = f"  {time_names_5[t]:<25} "
                for r in rating_labels:
                    d = matrix_5[t][r]
                    line += (f"{d['w']/d['n']*100:>5.1f}% ({d['n']:>3}) "
                             if d["n"] > 0 else f"{'—':>12} ")
                f.write(line + "\n")

    conn.close()
    print(f"\n✅ {path}")


# ============================================================
# 4. MISSED BERSERK — упущенный переход в режим игры на флаг (<10с)
# ============================================================
def report_missed_berserk(user_id: int = OWNER_USER_ID, time_class: str = DEFAULT_TIME_CLASS):
    tc = validate_time_class(time_class)
    clause, scope_params = scope_where(user_id, tc)
    player = _player_for(user_id)

    conn = _conn()
    cur = conn.cursor()
    path = os.path.join(REPORTS_DIR, "missed_berserk.txt")

    cur.execute(
        f"""
        SELECT url, white, black, won, draw, reason, clocks, eval_history, end_berserk, my_rating
        FROM games
        WHERE is_cheater=0 AND is_lag=0 AND won=0 AND end_berserk=0 AND {clause}
        """,
        scope_params,
    )
    games = cur.fetchall()

    missed = []
    for row in games:
        url, white, black, won, draw, reason, clocks_raw, evals_raw, end_berserk, my_rating = row
        if reason not in ("просрочка", "отключение"):
            continue
        clocks, hist = _load_clocks_evals(url, clocks_raw, evals_raw)
        if not clocks or not hist:
            continue
        player_is_white = _is_player_white(white, player)
        trigger_move = None
        trigger_my_time = 0
        trigger_opp_time = 0
        for move, ev in hist:
            clock_idx = ((move - 1) * 2 if player_is_white else (move - 1) * 2 + 1)
            if clock_idx >= len(clocks):
                continue
            my_t = clocks[clock_idx]
            opp_t = clocks[clock_idx - 1] if clock_idx > 0 else clocks[0]
            if my_t < 10.0 and ev >= 0 and opp_t > 2.0:
                trigger_move = move
                trigger_my_time = my_t
                trigger_opp_time = opp_t
                break
        if trigger_move:
            missed.append({
                "url": url,
                "white": white,
                "black": black,
                "trigger_move": trigger_move,
                "my_t": trigger_my_time,
                "opp_t": trigger_opp_time,
            })

    with open(path, "w", encoding="utf-8") as f:
        f.write("=" * 60 + f"\n УПУЩЕННЫЙ ПЕРЕХОД НА ФЛАГ (ВХОД В ЦЕЙТНОТ <10с) | user_id={user_id} | tc={tc}\n" + "=" * 60 + "\n\n")
        f.write(f"Всего поражений по времени: {len(games)}\n")
        pct = len(missed) / len(games) * 100 if games else 0
        f.write(f"Из них вход в <10с при равной/лучшей позиции: {len(missed)} ({pct:.1f}%)\n\n")
        f.write(f"  {'Соперник':<20} {'Ход':<6} {'Мое время':<10} {'Время соп.':<10}\n")
        for g in missed[:15]:
            opp = g["black"] if _is_player_white(g["white"], player) else g["white"]
            f.write(f"  {opp[:18]:<20} {g['trigger_move']:<6} "
                    f"{g['my_t']:<10.1f} {g['opp_t']:<10.1f}\n")

    conn.close()
    print(f"\n✅ {path}")


# ============================================================
# 5. TIME GAP ANALYSIS — флаг-цугцванг при сливе перевеса
# ============================================================
def report_time_gap_analysis(user_id: int = OWNER_USER_ID, time_class: str = DEFAULT_TIME_CLASS):
    tc = validate_time_class(time_class)
    clause, scope_params = scope_where(user_id, tc)
    player = _player_for(user_id)

    conn = _conn()
    cur = conn.cursor()
    path = os.path.join(REPORTS_DIR, "time_gap_analysis.txt")

    cur.execute(
        f"""
        SELECT url, white, black, won, draw, reason, max_eval_advantage,
               clocks, eval_history, opening, end_time
        FROM games
        WHERE is_cheater=0 AND is_lag=0 AND max_eval_advantage >= 300 AND won=0 AND {clause}
        """,
        scope_params,
    )
    games = cur.fetchall()

    deficit_games = []
    for row in games:
        url, white, black, won, draw, reason, max_adv, clocks_raw, evals_raw, opening, end_time = row
        clocks, hist = _load_clocks_evals(url, clocks_raw, evals_raw)
        if not clocks or not hist:
            continue
        player_is_white = _is_player_white(white, player)

        peak_idx = None
        drop_idx = None
        for i, (move, ev) in enumerate(hist):
            if ev >= 300 and peak_idx is None:
                peak_idx = i
            if peak_idx is not None and ev < 100 and drop_idx is None:
                drop_idx = i
        if peak_idx is None:
            continue
        if drop_idx is None:
            drop_idx = len(hist) - 1
        move_drop = hist[drop_idx][0]
        clock_idx = (move_drop - 1) * 2 if player_is_white else (move_drop - 1) * 2 + 1
        if clock_idx >= len(clocks):
            continue
        my_time = clocks[clock_idx]
        opp_time = clocks[clock_idx - 1] if clock_idx > 0 else clocks[0]
        time_diff = my_time - opp_time
        if time_diff <= -3.0:
            deficit_games.append({
                "url": url,
                "white": white,
                "black": black,
                "won": won,
                "draw": draw,
                "reason": reason,
                "max_adv": max_adv,
                "my_time": my_time,
                "opp_time": opp_time,
                "time_diff": time_diff,
            })

    with open(path, "w", encoding="utf-8") as f:
        f.write("=" * 60 + f"\n АНАЛИЗ ДЕФИЦИТА ВРЕМЕНИ (ФЛАГ-ЦУГЦВАНГ) | user_id={user_id} | tc={tc}\n" + "=" * 60 + "\n\n")
        f.write(f"Всего партий со слитым перевесом: {len(games)}\n")
        pct = len(deficit_games) / len(games) * 100 if games else 0
        f.write(f"Партий, где у соперника было на 3+ сек больше при сливе: "
                f"{len(deficit_games)} ({pct:.1f}%)\n\n")
        f.write(f"  {'Соперник':<20} {'Рез.':<10} {'Перевес':<10} "
                f"{'Мое время':<10} {'Время соп.':<10} {'Дефицит'}\n")
        deficit_games.sort(key=lambda x: x["time_diff"])
        for g in deficit_games[:15]:
            res = "Ничья" if g["draw"] else "Пораж"
            opp = g["black"] if _is_player_white(g["white"], player) else g["white"]
            adv_str = f"+{g['max_adv']/100:.1f}"
            f.write(f"  {opp[:18]:<20} {res:<10} {adv_str:<10} "
                    f"{g['my_time']:<10.1f} {g['opp_time']:<10.1f} "
                    f"{g['time_diff']:<+.1f} сек\n")

    conn.close()
    print(f"\n✅ {path}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--user-id", type=int, default=int(os.environ.get("ANALYZE_USER_ID", "0") or 0))
    parser.add_argument("--time-class", type=str, default=os.environ.get("ANALYZE_TIME_CLASS", "bullet"))
    args = parser.parse_args()

    user_id = args.user_id if args.user_id > 0 else _common.get_active_user_id()
    tc_raw = str(args.time_class or "bullet").strip().lower()
    if tc_raw not in _common.VALID_TIME_CLASSES:
        tc_raw = DEFAULT_TIME_CLASS
    time_class = validate_time_class(tc_raw)

    print("=" * 60)
    print(f" 07_endgame.py — ЭНДШПИЛЬ + ЦЕЙТНОТ И ФЛАГИ (v29.0, user_id={user_id}, tc={time_class})")
    print("=" * 60)

    if not os.path.exists(DB_FILE):
        print(f"❌ Не найдена {DB_FILE}. Запусти 03_migrate_sqlite.py.")
        return

    print("\n── 1/5. Endgame skills ──")
    report_endgame_skills(user_id=user_id, time_class=time_class)

    print("\n── 2/5. Endgame trainer ──")
    report_endgame_trainer(user_id=user_id, time_class=time_class)

    print("\n── 3/5. Berserk / time-trouble zone ──")
    report_berserk_zone(user_id=user_id, time_class=time_class)

    print("\n── 4/5. Missed flag mode ──")
    report_missed_berserk(user_id=user_id, time_class=time_class)

    print("\n── 5/5. Time gap analysis (флаг-цугцванг) ──")
    report_time_gap_analysis(user_id=user_id, time_class=time_class)

    print(f"\n✅ Все 5 отчётов в: {REPORTS_DIR}")


if __name__ == "__main__":
    main()