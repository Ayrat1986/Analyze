# File: src/analysis/psych_state/daily_checkin.py
# Repo: Ayrat1986/Analyze
# Version: v26.0
# Date: 2026-12-24
# Изменения v26.0:
#  - checkins теперь имеет PK (user_id, date) после 03b.
#  - write_checkin(data, user_id=OWNER_USER_ID): INSERT с user_id + ON CONFLICT(user_id, date).
# ============================================================
import sqlite3
from datetime import datetime
from .common import _conn, OWNER_USER_ID


def _parse_checkin(s):
    aliases = {
        "сон": "sleep_hours", "sleep": "sleep_hours",
        "настроение": "mood", "mood": "mood",
        "энергия": "energy", "энер": "energy", "energy": "energy",
        "стресс": "stress", "stress": "stress",
        "заметка": "note", "note": "note",
    }
    result = {}
    for part in s.split(","):
        part = part.strip()
        if not part or "=" not in part:
            continue
        k, v = part.split("=", 1)
        key = aliases.get(k.strip().lower())
        if not key:
            print(f"⚠️ Неизвестный ключ: {k.strip()!r} (пропущен)")
            continue
        try:
            if key == "note":
                result[key] = v.strip()
            elif key == "sleep_hours":
                result[key] = float(v.strip().replace(",", "."))
            else:
                result[key] = int(v.strip())
        except ValueError:
            print(f"⚠️ Неверное значение для {k.strip()}: {v.strip()!r}")
    return result


def write_checkin(data, user_id: int = OWNER_USER_ID):
    uid = int(user_id) if user_id else OWNER_USER_ID
    conn = _conn()
    today = datetime.now().strftime("%Y-%m-%d")
    now_ts = int(datetime.now().timestamp())
    conn.execute(
        """
        INSERT INTO checkins (user_id, date, sleep_hours, mood, energy, stress, note, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(user_id, date) DO UPDATE SET
            sleep_hours = COALESCE(excluded.sleep_hours, checkins.sleep_hours),
            mood = COALESCE(excluded.mood, checkins.mood),
            energy = COALESCE(excluded.energy, checkins.energy),
            stress = COALESCE(excluded.stress, checkins.stress),
            note = COALESCE(excluded.note, checkins.note)
        """,
        (
            uid,
            today,
            data.get("sleep_hours"),
            data.get("mood"),
            data.get("energy"),
            data.get("stress"),
            data.get("note"),
            now_ts,
        ),
    )
    conn.commit()
    conn.close()
    print(f"✅ Чек-ин user_id={uid} на {today}: {data}")