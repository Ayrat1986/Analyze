# File: src/analysis/opponents/trainer.py
# Repo: Ayrat1986/Analyze
# Version: v29.0
# Date: 2026-12-24
# Изменения v29.0:
#  - Мультипользовательский фильтр: report_anti_aggressor_trainer(user_id, time_class).
#  - Joins blunders↔games по составному FK (g.url = b.game_url AND g.user_id = b.user_id).
#  - style_map считается для username активного пользователя (get_player_for_user).
# ============================================================
import os
import csv

from core.стили import get_opponent_style_map
from .common import (
    _conn,
    REPORTS_DIR,
    PLAYER,
    get_scope,
    get_player_for_user,
    OWNER_USER_ID,
    DEFAULT_TIME_CLASS,
    validate_time_class,
)


def report_anti_aggressor_trainer(
    user_id: int = OWNER_USER_ID,
    time_class: str = DEFAULT_TIME_CLASS,
):
    tc = validate_time_class(time_class)
    player = get_player_for_user(user_id)
    clause_g, scope_params_g = get_scope(user_id, tc, alias="g")

    conn = _conn()
    cur = conn.cursor()

    # §C1: кэш стилей (in-memory) вместо прямого парсинга; для активного пользователя
    style_map = get_opponent_style_map(conn, player, user_id=user_id, time_class=tc)

    cur.execute(
        f"""
        SELECT g.url, g.white, g.black, g.opp_username, b.move_num, b.loss_cp,
               b.fen_before, b.best_move_uci, b.pattern_tag
        FROM blunders b JOIN games g ON g.url = b.game_url AND g.user_id = b.user_id
        WHERE {clause_g}
          AND b.is_my_blunder=1 AND b.is_berserk=0 AND b.is_instant=0
          AND b.loss_cp > 200
          AND b.fen_before IS NOT NULL AND b.fen_before != ''
        """,
        scope_params_g,
    )
    rows = cur.fetchall()

    aggressive_blunders = []
    for url, white, black, opp, mn, loss, fen, best, tag in rows:
        opp_clean = (opp or "").lower()
        if style_map.get(opp_clean) == "aggressive":
            aggressive_blunders.append({
                "url": url,
                "white": white,
                "black": black,
                "opp": opp,
                "move_num": mn,
                "loss_cp": loss,
                "fen": fen,
                "best_move": best,
                "tag": tag,
            })

    aggressive_blunders.sort(key=lambda x: x["loss_cp"], reverse=True)

    training_dir = os.path.join(REPORTS_DIR, "training")
    os.makedirs(training_dir, exist_ok=True)

    csv_path = os.path.join(training_dir, "anti_aggressor.csv")
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow([
            "url", "white", "black", "opponent", "move_num",
            "loss_cp", "fen", "best_move", "pattern",
        ])
        for b in aggressive_blunders[:100]:
            writer.writerow([
                b["url"], b["white"], b["black"], b["opp"],
                b["move_num"], b["loss_cp"], b["fen"],
                b["best_move"], b["tag"],
            ])

    txt_path = os.path.join(REPORTS_DIR, "anti_aggressor_trainer.txt")
    with open(txt_path, "w", encoding="utf-8") as f:
        def w(line=""):
            print(line)
            f.write(line + "\n")

        w("=" * 60)
        w(" 🛡️ ТРЕНАЖЕР АНТИ-АГРЕССОРА")
        w("=" * 60)
        w(f"Игрок: {player or '—'} | user_id={user_id} | time_class={tc}")
        w(f"Найдено зевков против агрессоров: {len(aggressive_blunders)}")
        w("Топ-5 позиций для разбора (открой в Lichess):")
        w()

        for b in aggressive_blunders[:5]:
            w(f"• Ход {b['move_num']} (потеря {b['loss_cp']} CP). Паттерн: {b['tag']}")
            w(f"  Соперник: {b['opp']}")
            w(f"  FEN: {b['fen']}")
            w(f"  Лучший ход: {b['best_move']}")
            w(f"  Тренируй: https://lichess.org/analysis/standard/{b['fen'].replace(' ', '_')}")
            w()

    conn.close()
    print(f"\n✅ {txt_path}")
    print(f"✅ {csv_path}")