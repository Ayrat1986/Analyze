# File: src/analysis/middlegame/transition.py
# Repo: Ayrat1986/Analyze
# Version: v29.0
# Date: 2026-12-24
# Изменения v29.0:
#  - Мультипользовательский фильтр: report_transition_errors(user_id, time_class).
#  - Joins blunders↔games по составному FK (g.url = b.game_url AND g.user_id = b.user_id).
# ============================================================
from analysis.common import report_context
from .common import (
    _conn,
    get_scope,
    OWNER_USER_ID,
    DEFAULT_TIME_CLASS,
)


def report_transition_errors(
    user_id: int = OWNER_USER_ID,
    time_class: str = DEFAULT_TIME_CLASS,
):
    conn = _conn()
    cur = conn.cursor()
    scope_g, scope_params_g = get_scope(user_id, time_class, alias="g")

    with report_context("transition_errors") as w:
        w.w_separator(title="TRANSITION ERRORS: переход дебют → миттельшпиль")
        w.w(f"user_id={user_id} | time_class={time_class}")
        w.w("Ошибки на ходах 10-15 — самый уязвимый момент после дебюта.")
        w.w()

        cur.execute(
            f"""
            SELECT substr(g.eco, 1, 3) AS eco3,
                   COUNT(*),
                   ROUND(AVG(MIN(b.loss_cp, 1000))),
                   SUM(CASE WHEN g.won=0 AND g.draw=0 THEN 1 ELSE 0 END)
            FROM blunders b JOIN games g ON g.url=b.game_url AND g.user_id=b.user_id
            WHERE {scope_g} AND b.is_my_blunder=1 AND b.is_berserk=0 AND b.is_instant=0
              AND b.move_num BETWEEN 10 AND 15
            GROUP BY eco3 HAVING COUNT(*) >= 3
            ORDER BY COUNT(*) DESC LIMIT 15
            """,
            scope_params_g,
        )
        rows = cur.fetchall()

        if not rows:
            w.w("✅ Ошибок на переходе нет — отлично!")
        else:
            w.w("📊 ТОП-15 ДЕБЮТОВ, где теряешь нить при переходе:")
            w.w(f"  {'ECO':<6} {'Ошибок':<8} {'Ср. потеря':<12} {'Слито игр':<10}")
            for eco, cnt, avg_loss, lost in rows:
                w.w(f"  {eco:<6} {cnt:<8} {avg_loss:<12.0f} {lost:<10}")

            w.w()
            w.w("🎯 ВЕРДИКТ:")
            top3 = rows[:3]
            w.w(f"  Топ-3 проблемных перехода: {', '.join(r[0] for r in top3)}")
            w.w("  Это не «не знаю план», а «знаю план, но не удерживаю».")
            w.w("  Правило: перед ходом 10-15 — пауза 2 сек, проверь 3 вещи:")
            w.w("    1. Куда смотрит его последняя фигура (Вектор)?")
            w.w("    2. Где мой самый слабый пункт?")
            w.w("    3. Могу ли я упростить, не теряя перевеса?")

        w.w()
        w.w("📊 РАСПРЕДЕЛЕНИЕ ОШИБОК ПО ХОДАМ (10-25):")

        cur.execute(
            f"""
            SELECT
                CASE
                    WHEN b.move_num BETWEEN 10 AND 15 THEN '10-15 (переход)'
                    WHEN b.move_num BETWEEN 16 AND 20 THEN '16-20'
                    WHEN b.move_num BETWEEN 21 AND 25 THEN '21-25'
                END AS window,
                COUNT(*)
            FROM blunders b JOIN games g ON g.url=b.game_url AND g.user_id=b.user_id
            WHERE {scope_g} AND b.is_my_blunder=1 AND b.is_berserk=0 AND b.is_instant=0
              AND b.move_num BETWEEN 10 AND 25
            GROUP BY window ORDER BY window
            """,
            scope_params_g,
        )
        win_rows = cur.fetchall()
        total_w = sum(r[1] for r in win_rows) or 1
        for window, cnt in win_rows:
            bar = "█" * int(cnt / total_w * 40)
            w.w(f"  {window:<22} {cnt:>4} ({cnt/total_w*100:>4.1f}%) {bar}")

    conn.close()