# File: src/02a_check_cheaters.py
# Repo: Ayrat1986/Analyze
# Version: v19.9
# Date: 2026-12-24
# Изменения v19.9:
#  - Мультипользовательский сбор соперников: --user-id (0=все активные), --time-class.
#  - Убран verify=False (§18/§31): используется ASCII ca-bundle или verify=True.
#  - Сбор соперников из cache/db привязан к username каждого пользователя.
# ============================================================
from curl_cffi import requests
import argparse
import json
import os
import re
import shutil
import sqlite3
import time
import traceback
from datetime import datetime, timezone, timedelta

import _common
from _chess_utils import _HARDCODED_CHEATERS

try:
    import certifi
except ImportError:
    certifi = None

CACHE_FILE = str(_common.BASE_DIR / "data" / "chess_api_cache.json")
CA_BUNDLE_FILE = str(_common.BASE_DIR / "data" / "cacert.pem")
DB_FILE = str(_common.BASE_DIR / "data" / "chess.db")
CHEATERS_FILE = str(_common.BASE_DIR / "data" / "cheaters.txt")
CHECKED_FILE = str(_common.BASE_DIR / "data" / "checked_players.txt")
PLAYER = _common.CONFIG.get("player", "")
EMAIL = _common.CONFIG.get("email", "")
DAYS_TO_FETCH = 365

HEADERS = {"User-Agent": f"MyChessExport/1.0 (contact: {EMAIL})"}


def _resolve_ca_bundle():
    """ASCII-путь к cacert.pem (обход curl(77) на Windows). verify=False не используется (§18)."""
    try:
        if certifi is not None:
            src_pem = certifi.where()
            if src_pem and os.path.exists(src_pem):
                if CA_BUNDLE_FILE.isascii():
                    os.makedirs(os.path.dirname(CA_BUNDLE_FILE), exist_ok=True)
                    if (not os.path.exists(CA_BUNDLE_FILE)
                            or os.path.getsize(CA_BUNDLE_FILE) != os.path.getsize(src_pem)):
                        shutil.copyfile(src_pem, CA_BUNDLE_FILE)
                    return CA_BUNDLE_FILE
                if src_pem.isascii():
                    return src_pem
    except Exception:
        pass
    return True


# ============================================================
# CHEATERS — dict{opp: date}
# ============================================================
def load_known_cheaters_dict() -> dict:
    """
    Читает data/cheaters.txt.
    Возвращает {nick: "YYYY-MM-DD"}.
    Fallback: _HARDCODED_CHEATERS с датой 2026-01-01.
    """
    if not os.path.exists(CHEATERS_FILE):
        return {c: "2026-01-01" for c in _HARDCODED_CHEATERS}

    result = {}
    with open(CHEATERS_FILE, "r", encoding="utf-8") as f:
        for line in f:
            raw = line.strip()
            if not raw:
                continue
            parts = raw.split("#", 1)
            nick = parts[0].strip().lower()
            if not nick:
                continue
            if nick.startswith("=") or "найденные" in nick or "читеров не" in nick:
                continue
            date_str = "2026-01-01"
            if len(parts) > 1:
                comment = parts[1]
                m = re.search(r"(\d{4}-\d{2}-\d{2})", comment)
                if m:
                    date_str = m.group(1)
            result[nick] = date_str

    return result if result else {c: "2026-01-01" for c in _HARDCODED_CHEATERS}


def save_cheaters(cheaters: dict) -> None:
    """
    Сохраняет dict{opp: date} в cheaters.txt.
    НЕ перезаписывает старые даты.
    """
    os.makedirs(os.path.dirname(CHEATERS_FILE), exist_ok=True)
    with open(CHEATERS_FILE, "w", encoding="utf-8") as f:
        f.write("НАЙДЕННЫЕ ЧИТЕРЫ:\n" + "=" * 30 + "\n")
        for c in sorted(cheaters.keys()):
            date_str = cheaters[c]
            f.write(f"{c} # добавлен {date_str}\n")


# ============================================================
# CHECKED — set (без дат)
# ============================================================
def load_checked_players() -> set:
    if not os.path.exists(CHECKED_FILE):
        return set()
    result = set()
    with open(CHECKED_FILE, "r", encoding="utf-8") as f:
        for line in f:
            s = line.split("#")[0].strip().lower()
            if s:
                result.add(s)
    return result


def save_checked(checked: set) -> None:
    today = datetime.now().strftime("%Y-%m-%d")
    os.makedirs(os.path.dirname(CHECKED_FILE), exist_ok=True)
    with open(CHECKED_FILE, "w", encoding="utf-8") as f:
        for c in sorted(checked):
            f.write(f"{c} # проверен {today}\n")


# ============================================================
# ОППОНЕНТЫ
# ============================================================
def _games_cols(conn) -> set:
    try:
        return {str(r[1]) for r in conn.execute("PRAGMA table_info(games)").fetchall()}
    except Exception:
        return set()


def get_opponents_from_db(
    days: int = DAYS_TO_FETCH,
    user_id: int = 0,
    time_class: str = "all",
) -> set:
    """Резервный сбор соперников из SQLite (chess.db), если JSON-кэш пуст или битый."""
    if not os.path.exists(DB_FILE):
        return set()
    try:
        conn = sqlite3.connect(DB_FILE)
        cols = _games_cols(conn)
        cutoff_ts = int((datetime.now(timezone.utc) - timedelta(days=days)).timestamp())

        if int(user_id) > 0:
            users = [_common.get_user_by_id(int(user_id))]
            users = [u for u in users if u]
        else:
            users = _common.get_active_users()

        opponents = set()
        tc = str(time_class or "all").strip().lower()
        for user in users:
            uid = int(user["id"])
            username = str(user.get("username") or "").strip().lower()
            if not username:
                continue

            where = ["end_time >= ?"]
            params: list = [cutoff_ts]
            if "user_id" in cols:
                where.append("user_id = ?")
                params.append(uid)
            if tc != "all" and "time_class" in cols:
                where.append("time_class = ?")
                params.append(tc)

            cur = conn.execute(
                f"SELECT white, black FROM games WHERE {' AND '.join(where)}",
                params,
            )
            for w, b in cur.fetchall():
                w_l = (w or "").lower()
                b_l = (b or "").lower()
                if w_l == username and b_l:
                    opponents.add(b_l)
                elif b_l == username and w_l:
                    opponents.add(w_l)

        conn.close()
        return opponents
    except Exception as e:
        print(f"⚠️ Не удалось прочитать соперников из БД: {e}")
        return set()


def _games_from_cache_for_user(
    cache: dict,
    username: str,
    days: int,
    time_class: str,
) -> list:
    if not username:
        return []
    player_lower = username.lower()
    archives_url = f"https://api.chess.com/pub/player/{player_lower}/games/archives"
    archives_data = cache.get(archives_url)
    if archives_data is None:
        alt_url = f"https://api.chess.com/pub/player/{username}/games/archives"
        archives_data = cache.get(alt_url)
    if not archives_data:
        return []

    archives = archives_data.get("archives", [])
    now_utc = datetime.now(timezone.utc)
    current_month_url = (
        f"https://api.chess.com/pub/player/{player_lower}/games/"
        f"{now_utc.year}/{now_utc.month:02d}"
    )
    prev_month_date = now_utc.replace(day=1) - timedelta(days=1)
    prev_month_url = (
        f"https://api.chess.com/pub/player/{player_lower}/games/"
        f"{prev_month_date.year}/{prev_month_date.month:02d}"
    )

    all_urls = [current_month_url, prev_month_url] + list(reversed(archives))
    cutoff_ts = int((datetime.now(timezone.utc) - timedelta(days=days)).timestamp())
    tc_wanted = str(time_class or "all").strip().lower()

    games = []
    seen = set()
    for url in all_urls:
        if url in seen:
            continue
        seen.add(url)
        data = cache.get(url)
        if not data:
            continue
        for g in data.get("games", []):
            if g.get("end_time", 0) < cutoff_ts:
                continue
            if tc_wanted != "all" and str(g.get("time_class", "")).lower() != tc_wanted:
                continue
            games.append(g)
    return games


def get_opponents_from_cache(
    days: int = DAYS_TO_FETCH,
    user_id: int = 0,
    time_class: str = "all",
) -> set:
    if not os.path.exists(CACHE_FILE):
        print(f"⚠️ Нет {CACHE_FILE}. Запусти 01_fetch_chess_api.py.")
        return get_opponents_from_db(days, user_id=user_id, time_class=time_class)

    try:
        with open(CACHE_FILE, "r", encoding="utf-8") as f:
            cache = json.load(f)
    except (json.JSONDecodeError, Exception) as e:
        print(f"❌ Файл кэша {CACHE_FILE} пуст или повреждён ({e}).")
        print("   💡 Запусти 01_fetch_chess_api.py, чтобы пересоздать кэш.")
        db_opps = get_opponents_from_db(days, user_id=user_id, time_class=time_class)
        if db_opps:
            print(f"   🔄 Беру резервный список соперников из chess.db: {len(db_opps)}")
        return db_opps

    if int(user_id) > 0:
        users = [_common.get_user_by_id(int(user_id))]
        users = [u for u in users if u]
    else:
        users = _common.get_active_users()

    opponents = set()
    tc_wanted = str(time_class or "all").strip().lower()
    found_any = False

    for user in users:
        provider = str(user.get("provider", "")).lower()
        username = str(user.get("username") or "").strip()
        if provider == "lichess":
            continue
        if not username:
            continue
        games = _games_from_cache_for_user(cache, username, days, tc_wanted)
        if games:
            found_any = True
        player_lower = username.lower()
        for g in games:
            white = (g.get("white", {}).get("username") or "").lower()
            black = (g.get("black", {}).get("username") or "").lower()
            if white == player_lower and black:
                opponents.add(black)
            elif black == player_lower and white:
                opponents.add(white)

    if not found_any:
        db_opps = get_opponents_from_db(days, user_id=user_id, time_class=tc_wanted)
        if db_opps:
            print(f"🔄 В кэше не нашли игр — беру резервный список из chess.db: {len(db_opps)}")
        return db_opps

    return opponents


def check_one(opp: str) -> tuple[str, str | None]:
    try:
        url = f"https://api.chess.com/pub/player/{opp}"
        res = requests.get(
            url,
            headers=HEADERS,
            impersonate="safari184",
            verify=_resolve_ca_bundle(),
            timeout=15,
        )
        if res.status_code == 200:
            data = res.json()
            status = (data.get("status") or "").lower()
            if "fair_play" in status or "closed" in status:
                return "cheater", status
            return "ok", status
        if res.status_code == 429:
            return "rate_limit", None
        if res.status_code == 404:
            return "ok", "404"
        return "error", f"HTTP {res.status_code}"
    except Exception as e:
        return "error", str(e)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true", help="Перепроверить всех")
    parser.add_argument("--limit", type=int, default=0, help="Макс. новых за запуск")
    parser.add_argument("--user-id", type=int, default=0, help="0 = все активные")
    parser.add_argument("--time-class", type=str, default="all", help="bullet/blitz/rapid/all")
    parser.add_argument("--days", type=int, default=DAYS_TO_FETCH)
    args = parser.parse_args()

    print("=" * 60)
    print(" 02a_check_cheaters.py — v19.9 (multiuser + safe cache + DB fallback)")
    print("=" * 60)

    if int(args.user_id) > 0:
        u = _common.get_user_by_id(args.user_id)
        if not u or not u.get("username"):
            print("⚠️ В config.json/БД нет пользователя с username — прерываю.")
            return

    opponents = get_opponents_from_cache(
        args.days, user_id=args.user_id, time_class=args.time_class
    )
    print(f"🎯 Соперников за {args.days} дней (user_id={args.user_id}, tc={args.time_class}): {len(opponents)}")

    existing_cheaters = load_known_cheaters_dict()
    checked = set() if args.force else load_checked_players()

    to_check = [
        o for o in opponents
        if o not in existing_cheaters and o not in checked
    ]
    if args.limit:
        to_check = to_check[: args.limit]

    print(f"🚫 Уже в cheaters.txt: {len(existing_cheaters)}")
    print(f"✅ Уже проверено: {len(checked)}")
    print(f"🔄 К проверке сейчас: {len(to_check)}")

    if not to_check:
        print("✅ Все соперники уже проверены. Готово.")
        return

    today = datetime.now().strftime("%Y-%m-%d")
    new_cheaters = {}
    new_checked = set()
    rate_limited = False

    for i, opp in enumerate(to_check, 1):
        if i % 10 == 0 or i == 1:
            print(f"  ... {i}/{len(to_check)}")
        status, extra = check_one(opp)
        if status == "cheater":
            new_cheaters[opp] = today
            print(f"  🚨 {opp}: {extra}")
        elif status == "ok":
            new_checked.add(opp)
        elif status == "rate_limit":
            print(f"  ⚠️ 429 на {opp}. Пауза 60 сек...")
            time.sleep(60)
            rate_limited = True
            status2, extra2 = check_one(opp)
            if status2 == "cheater":
                new_cheaters[opp] = today
            elif status2 == "ok":
                new_checked.add(opp)
        else:
            print(f"  ⚠️ {opp}: {extra}")

        time.sleep(0.8)

    all_cheaters = {**existing_cheaters, **new_cheaters}
    all_checked = checked | new_checked

    save_cheaters(all_cheaters)
    save_checked(all_checked)

    print(f"\n✅ Готово.")
    print(f"   Новых читеров: {len(new_cheaters)}")
    print(f"   Новых проверено: {len(new_checked)}")
    print(f"   Всего читеров в файле: {len(all_cheaters)}")
    if rate_limited:
        print("   ⚠️ Был rate limit, часть могла не провериться — запусти снова")


if __name__ == "__main__":
    main()