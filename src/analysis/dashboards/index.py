# File: src/analysis/dashboards/index.py
# Repo: Ayrat1986/Analyze
# Version: v30.2
# Date: 2026-12-25
# Изменения v30.2:
#  - Мультипользовательский фильтр: build_index(w, user_id, time_class),
#    write_index(user_id, time_class).
#  - Все вызовы key_numbers/full_dynamics/monitoring_snapshot/
#    lag_and_timeout_summary/opening_moves_summary/top3_weaknesses/
#    aggression_by_* получают user_id и time_class.
# ============================================================
import os
from datetime import datetime

import _common
from analysis.common import PLAYER
from analysis.dashboard_helpers import (
    aggression_by_moves,
    aggression_by_phase,
    aggression_by_rating,
    dynamic_today_actions,
    full_dynamics,
    key_numbers,
    lag_and_timeout_summary,
    monitoring_snapshot,
    opening_moves_summary,
    top3_weaknesses,
)

try:
    from core.user_scope import (
        OWNER_USER_ID,
        DEFAULT_TIME_CLASS,
        validate_time_class,
    )
except Exception:
    OWNER_USER_ID = 1
    DEFAULT_TIME_CLASS = "bullet"

    def validate_time_class(tc: str) -> str:
        s = str(tc or DEFAULT_TIME_CLASS).strip().lower()
        return s or DEFAULT_TIME_CLASS

INDEX_VERSION = "v30.2"
INDEX_UPDATED = "2026-12-25"


def _fmt_signed(val: int) -> str:
    return f"{val:+d}" if val != 0 else "0"


def build_index(
    w,
    user_id: int = OWNER_USER_ID,
    time_class: str = DEFAULT_TIME_CLASS,
):
    tc = validate_time_class(time_class)

    w.w("#" * 74)
    w.w(
        f" 📊 DASHBOARD INDEX ({INDEX_VERSION}, ред. {INDEX_UPDATED}) — "
        f"{PLAYER} — {datetime.now().strftime('%Y-%m-%d %H:%M')}"
    )
    w.w(f" user_id={user_id} | time_class={tc}")
    w.w("#" * 74)
    w.w()

    # 1. Ключевые цифры за 90 дней
    w.w("📈 КЛЮЧЕВЫЕ ЦИФРЫ (90 дней):")
    for k, v in key_numbers(90, user_id=user_id, time_class=tc).items():
        w.w(f"  {k:<28} {v}")
    w.w()

    # 1.5. Ключевые цифры за 1 день
    w.w("⚡ КЛЮЧЕВЫЕ ЦИФРЫ (1 день / текущая сессия дня):")
    for k, v in key_numbers(1, user_id=user_id, time_class=tc).items():
        w.w(f"  {k:<28} {v}")
    w.w()

    # 2. Полная динамика
    w.w("📊 ПОЛНАЯ ДИНАМИКА (Рейтинг, Точность, Скорость, Агрессия, Тильт):")
    w.w(
        f"  {'Окно':<10} {'Игр':<6} {'Дом':<6} {'Пик':<6} {'Дно':<6} "
        f"{'Win%':<6} {'AvgOpp':<7} {'GameR':<7} {'SpeedR':<7} {'AggrR':<7} {'StateR':<7} {'CombR':<7} "
        f"{'Δ':<6} {'ΔGS':<6} {'ΔAS':<6} {'AvgT':<6} "
        f"{'Perf':<6} {'P10':<6} {'P50':<6} {'P90':<6} {'ACPL':<6}"
    )
    w.w("  " + "-" * 145)
    dynamics = full_dynamics(user_id=user_id, time_class=tc)
    for d in dynamics:
        if d.get("games", 0) == 0:
            w.w(
                f"  {d.get('window', ''):<10} {'0':<6} {'—':<6} {'—':<6} {'—':<6} "
                f"{'—':<6} {'—':<7} {'—':<7} {'—':<7} {'—':<7} {'—':<7} {'—':<7} "
                f"{'—':<6} {'—':<6} {'—':<6} {'—':<6} "
                f"{'—':<6} {'—':<6} {'—':<6} {'—':<6} {'—':<6}"
            )
            continue

        home = d.get("home", 0)
        gamr = d.get("gamr", 0)
        speedr = d.get("speedr", 0)
        aggr_r = d.get("aggr_r", 0)
        state_r = d.get("state_r", 0)
        combr = d.get("combined_r", 0)

        delta_str = _fmt_signed(d.get("delta", combr - home))
        delta_gs_str = _fmt_signed(d.get("delta_gs", gamr - speedr))
        delta_as_str = _fmt_signed(d.get("delta_as", aggr_r - state_r))

        w.w(
            f"  {d.get('window', ''):<10} {d.get('games', 0):<6} {home:<6} {d.get('peak', 0):<6} {d.get('bottom', 0):<6} "
            f"{d.get('win_rate', 0):<6} {d.get('avg_opp', 0):<7} {gamr:<7} {speedr:<7} {aggr_r:<7} {state_r:<7} {combr:<7} "
            f"{delta_str:<6} {delta_gs_str:<6} {delta_as_str:<6} {d.get('avg_time', 0):<6.2f} "
            f"{d.get('perf', 0):<6} {d.get('p10', 0):<6} {d.get('p50', 0):<6} {d.get('p90', 0):<6} {d.get('acpl', 0):<6}"
        )

    w.w("  💡 Дом/Пик/Дно — ср./макс/мин рейтинг; AvgOpp — ср. рейтинг соперников; AvgT — сек/ход.")
    w.w("  💡 CombR = 0.25·(GameR + SpeedR + AggrR + StateR). Δ = CombR − Дом (>+20 потенциал роста, <−20 риск просадки).")
    w.w("  💡 ΔGS = GameR − SpeedR (точность vs темп, норма [−30; +30]); ΔAS = AggrR − StateR (>+40 перегрев, <−40 пассивность).")
    w.w()

    # 3. Мониторинг динамики
    snapshots = monitoring_snapshot(user_id=user_id, time_class=tc)
    if snapshots:
        w.w("🎯 МОНИТОРИНГ ДИНАМИКИ (Снапшоты - 1/7/30/90 дней):")
        w.w(f"  {'Окно':<10} {'Дата':<12} {'CombR':<7} {'Δ':<6} {'StdDev':<7} {'ИндексОх.':<10} {'Охотник%'}")
        w.w("  " + "-" * 62)
        for s in snapshots:
            mark = "🔥" if s["window"] == "Сегодня" else "  "
            delta_val = int(s.get("delta")) if s.get("delta") is not None else 0
            delta_str = _fmt_signed(delta_val)
            combr = s.get("combined_r") or 0
            stddev = s.get("stddev_acpl") or 0
            agg = s.get("aggression") or 0
            hunter = s.get("hunter_pct") or 0
            w.w(f"  {mark}{s['window']:<8} {s['date']:<12} {combr:<7.0f} {delta_str:<6} {stddev:<7.1f} {agg:<10.1f} {hunter:.0f}%")
        w.w("  💡 StdDev — цель < 15. ИндексОх. > 8.0 = Охотник, < 8.0 = Защитник.")
        w.w()

    # 4. Контроль лагов и просрочек
    lag_stats = lag_and_timeout_summary(
        (1, 7, 90),
        include_session=True,
        user_id=user_id,
        time_class=tc,
    )
    w.w("📡 КОНТРОЛЬ ЛАГОВ И ПРОСРОЧЕК (Сессия <30м / 1д / 7д / 90д):")
    w.w(
        f"  {'Окно':<10} {'Игр':<6} {'Лаги':<12} {'Win% без':<10} {'Win% лаг':<10} "
        f"{'Потеря мин':<11} {'Потеря ср. (все)':<18} {'Потеря макс':<12} {'Пик хода':<10} {'Флаг (при +3.0)'}"
    )
    w.w("  " + "-" * 124)
    for st in lag_stats:
        if st["total"] == 0:
            w.w(
                f"  {st['window']:<10} {'0':<6} {'—':<12} {'—':<10} {'—':<10} "
                f"{'—':<11} {'—':<18} {'—':<12} {'—':<10} {'—'}"
            )
            continue
        lag_col = f"{st['lag_games']} ({st['lag_pct']:.1f}%)"
        min_col = f"{st['min_lost_sec']:.1f} с" if st["lag_games"] > 0 else "—"
        avg_col = f"{st['avg_lost_sec']:.1f} с ({st['avg_lost_all_sec']:.1f})" if st["lag_games"] > 0 else "—"
        max_col = f"{st['max_lost_sec']:.1f} с" if st["lag_games"] > 0 else "—"
        peak_col = f"{st['max_peak_sec']:.1f} с" if st["lag_games"] > 0 else "—"
        flag_col = f"{st['timeouts_total']} (из них +3.0: {st['timeouts_winning']})"
        w.w(
            f"  {st['window']:<10} {st['total']:<6} {lag_col:<12} {st['win_no_lag']:<10.1f} "
            f"{st['win_with_lag']:<10.1f} {min_col:<11} {avg_col:<18} {max_col:<12} {peak_col:<10} {flag_col}"
        )

    sess_st = next((x for x in lag_stats if x.get("is_session") and x.get("total", 0) > 0), None)
    if sess_st:
        status_txt = "активна" if sess_st.get("is_active_session") else f"завершена {sess_st.get('idle_min', 0)} мин назад"
        verdict_lag = sess_st.get("lag_verdict", "🟢 НОРМА: соединение стабильно.")
        w.w(f"  🚦 Статус сессии ({status_txt}): {verdict_lag}")
    w.w("  💡 Потеря ср. (все) = средний лаг в лагающих играх (в скобках — в среднем на все игры); Пик хода = макс. фриз за 1 ход.")
    w.w()

    # 5. Тактическая активность по рейтингам
    w.w("🥊 ТАКТИЧЕСКАЯ АКТИВНОСТЬ ПО РЕЙТИНГАМ (взятия + шахи на ход):")
    agg = aggression_by_rating(user_id=user_id, time_class=tc)
    if agg:
        w.w(f"  {'Рейтинг':<12} {'Игр':<6} {'Win%':<7} {'Активн.%'}")
        w.w("  " + "-" * 40)
        for a in agg:
            w.w(f"  {a['rating']:<12} {a['games']:<6} {a['win_rate']:<7} {a['aggression']}")
    else:
        w.w("  ⚠️ Нет данных (нужны PGN).")
    w.w()

    # 6. Дебюты по первым ходам
    w.w("♟️ ДЕБЮТЫ ПО ПЕРВЫМ ХОДАМ (Топ-15 за 365д, цвет + 4 хода):")
    open_moves = opening_moves_summary(
        days=365, limit=15, min_games=10,
        user_id=user_id, time_class=tc,
    )
    if open_moves:
        w.w(f"  {'ECO':<5} {'Цв.':<4} {'Первые 4 хода':<38} {'Игр':<5} {'Win%':<7} {'ACPL':<6} {'GameR':<6} {'AvgT'}")
        w.w("  " + "-" * 82)
        for o in open_moves:
            moves_col = o["moves"][:36] + ".." if len(o["moves"]) > 38 else o["moves"]
            w.w(
                f"  {o['eco']:<5} [{o['color']}]  {moves_col:<38} {o['games']:<5} "
                f"{o['win_rate']:<7.1f} {o['acpl']:<6.1f} {o['gamr']:<6} {o['avg_time']:.2f}"
            )
    else:
        w.w("  ⚠️ Нет данных.")
    w.w()

    # 7. Активность по фазам
    w.w("📊 АКТИВНОСТЬ И ВРЕМЯ ПО ФАЗАМ:")
    agg_phase = aggression_by_phase(user_id=user_id, time_class=tc)
    if agg_phase:
        w.w(f"  {'Фаза':<24} {'Игр':<5} {'Win%':<7} {'Активн.%':<10} {'AvgT'}")
        w.w("  " + "-" * 55)
        for p in agg_phase:
            w.w(f"  {p['phase']:<24} {p['games']:<5} {p['win_rate']:<7} {p['aggression']:<10} {p['avg_time']}")
    else:
        w.w("  ⚠️ Нет данных.")
    w.w()

    # 8. Походовый разбор
    w.w("⚔️ ПОХОДОВЫЙ РАЗБОР МИТТЕЛЬШПИЛЯ (поиск 'часа X'):")
    agg_moves = aggression_by_moves(user_id=user_id, time_class=tc)
    if agg_moves:
        w.w(f"  {'Ходы':<10} {'Игр':<5} {'Win%':<7} {'Активн.%':<10} {'AvgT'}")
        w.w("  " + "-" * 55)
        for m in agg_moves:
            avg_t_val = m["avg_time"]
            avg_t_str = f"{avg_t_val:.2f}" if isinstance(avg_t_val, (int, float)) else str(avg_t_val)
            w.w(f"  {m['range']:<10} {m['games']:<5} {m['win_rate']:<7} {m['aggression']:<10} {avg_t_str}")
        w.w("  💡 Ищи отрезок с высоким AvgT и низкой активностью — там теряется инициатива и время.")
    else:
        w.w("  ⚠️ Нет данных.")
    w.w()

    # 9. Вердикт
    w.w("🎯 ВЕРДИКТ (CombR vs Дом, ΔGS и Perf):")
    day90 = next((d for d in dynamics if d.get("window") == "90 дней"), None)
    day1 = next((d for d in dynamics if d.get("window") == "1 день"), None)

    if day90:
        d_90 = day90.get("delta", 0)
        d_gs_90 = day90.get("delta_gs", 0)
        w.w(f"  📌 90 дней: CombR = {day90.get('combined_r', 0)} vs Дом = {day90.get('home', 0)} (Δ {_fmt_signed(d_90)}).")
        if abs(d_gs_90) < 30:
            w.w(f"  ✅ Баланс темпа (90д): идеальный коридор (ΔGS {_fmt_signed(d_gs_90)}).")
        elif d_gs_90 > 30:
            w.w(f"  ⚠️ Баланс темпа (90д): перекос в точность (ΔGS {_fmt_signed(d_gs_90)}). Ты играешь слишком медленно.")
        else:
            w.w(f"  ⚠️ Баланс темпа (90д): перекос в скорость (ΔGS {_fmt_signed(d_gs_90)}). Ты играешь слишком быстро.")

    if day1 and day90:
        d_1 = day1.get("delta", 0)
        d_gs_1 = day1.get("delta_gs", 0)
        win_1 = day1.get("win_rate", 0)
        acpl_1 = day1.get("acpl", 0)
        acpl_90 = day90.get("acpl", 57.5)
        avg_t_1 = day1.get("avg_time", 0)
        avg_t_90 = day90.get("avg_time", 1.15)
        w.w(f"  🔥 Сегодня: CombR = {day1.get('combined_r', 0)} (Δ {_fmt_signed(d_1)} к дому дня, Perf = {day1.get('perf', 0)}).")
        if d_gs_1 > 50:
            if avg_t_1 > 0 and avg_t_1 <= avg_t_90:
                w.w(
                    f"     ⚡ Пиковая точность при быстром темпе (ΔGS {_fmt_signed(d_gs_1)}, {avg_t_1:.2f} сек/ход): "
                    f"GameR вырос быстрее SpeedR — держи этот ритм."
                )
            else:
                w.w(f"     ⚠️ Замедление темпа (ΔGS {_fmt_signed(d_gs_1)}): ускорься ближе к {avg_t_90:.2f} сек/ход.")
        elif d_gs_1 < -30:
            if win_1 > 55.0 and acpl_1 <= acpl_90 + 6.0:
                w.w(f"     ⚡ Прессинг по времени (ΔGS {_fmt_signed(d_gs_1)}): высокий темп при Win% {win_1:.1f}% — соперники не успевают за ритмом.")
            else:
                w.w(f"     ⚠️ Спешка (ΔGS {_fmt_signed(d_gs_1)}): точность просела (ACPL {acpl_1:.1f} против {acpl_90:.1f} за 90д) — сделай паузу 15 мин.")
    w.w()

    # 10. Топ-3 слабости
    w.w("🎯 ТОП-3 СЛАБОСТИ:")
    for i, (name, detail, ref) in enumerate(
        top3_weaknesses(user_id=user_id, time_class=tc), 1
    ):
        w.w(f"  {i}. {name} — {detail}")
        w.w(f"     → {ref}")
    w.w()

    # 11. Динамические действия на сегодня
    w.w("🎯 ЧТО ДЕЛАТЬ СЕГОДНЯ:")
    for i, action in enumerate(dynamic_today_actions(dynamics, lag_stats), 1):
        w.w(f"  {i}. {action}")
    w.w()

    w.w("📦 АРХИВ: dashboard_FINAL.txt (в корне) — полный текст всех отчётов.")
    w.w()


def write_index(
    user_id: int = OWNER_USER_ID,
    time_class: str = DEFAULT_TIME_CLASS,
):
    path = os.path.join(str(_common.BASE_DIR), "00_INDEX.txt")
    with open(path, "w", encoding="utf-8") as f:
        def w(line=""):
            print(line)
            f.write(str(line) + "\n")
        build_index(
            type("W", (), {"w": staticmethod(w)})(),
            user_id=user_id,
            time_class=time_class,
        )
    print(f"\n✅ {path}")