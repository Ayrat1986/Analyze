# File: src/core/terms.py
# Repo: Ayrat1986/Analyze
# Version: v1.0
# Date: 2026-12-28
# Публичный глоссарий терминов для UI/мобильного приложения.
# Внутренние термины (Клинок, Час X, Бухгалтер) оставлены только для u1-отчётов.
# ============================================================
from __future__ import annotations

PUBLIC_TERMS = {
    "acpl": {
        "ru": "ACPL (средняя потеря в сантипешках)",
        "en": "ACPL / Centipawn Loss (CPL)",
    },
    "game_r": {
        "ru": "Рейтинг точности",
        "en": "Accuracy Rating",
    },
    "speed_r": {
        "ru": "Рейтинг темпа",
        "en": "Pace Rating",
    },
    "aggr_r": {
        "ru": "Рейтинг активности",
        "en": "Initiative Rating",
    },
    "state_r": {
        "ru": "Рейтинг стабильности",
        "en": "Stability Rating",
    },
    "combined_r": {
        "ru": "Общий рейтинг",
        "en": "Overall Rating",
    },
    "perf_rating": {
        "ru": "Рейтинг результата (Perf)",
        "en": "Performance Rating",
    },
    "delta": {
        "ru": "Потенциал формы",
        "en": "Form Potential",
    },
    "delta_gs": {
        "ru": "Баланс точности и темпа",
        "en": "Accuracy–Speed Balance",
    },
    "delta_as": {
        "ru": "Баланс активности и стабильности",
        "en": "Initiative–Stability Balance",
    },
    "form_state": {
        "ru": "Состояние формы",
        "en": "Form State",
    },
    "timeouts_pct": {
        "ru": "Просрочки времени, %",
        "en": "Timeouts, %",
    },
    "dropped_advantage_pct": {
        "ru": "Упущенное преимущество (+3), %",
        "en": "Dropped Winning Advantage (+3), %",
    },
    "error_cascade_pct": {
        "ru": "Серии ошибок (каскады), % партий",
        "en": "Error Cascade, % of games",
    },
    "time_scramble_loss": {
        "ru": "Потери в спешке (<10 сек)",
        "en": "Time Scramble Loss (<10s)",
    },
    "first_blunder_window": {
        "ru": "Зона первых ошибок (ходы)",
        "en": "First Blunder Window (move range)",
    },
}


def public_term(key: str, lang: str = "ru") -> str:
    item = PUBLIC_TERMS.get(key)
    if not item:
        return key
    return item.get(lang) or item.get("ru") or key


def map_form_state(combined_r: float | None) -> str:
    """Публичное состояние формы по Overall Rating (шкала 3200)."""
    if combined_r is None:
        return "Unknown"
    val = float(combined_r)
    if val >= 2650:
        return "Peak"
    if val >= 2550:
        return "Optimal"
    if val >= 2450:
        return "Fatigued"
    if val >= 2300:
        return "Exhausted"
    return "Critical"


def build_public_glossary(lang: str = "ru") -> dict[str, str]:
    return {k: public_term(k, lang=lang) for k in PUBLIC_TERMS}