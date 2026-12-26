# File: src/01b_fetch_lichess.py
# Repo: Ayrat1986/Analyze
# Version: v1.0
# Date: 2026-12-26
#
# CLI: скачивает партии Lichess для пользователя с provider='lichess' из users,
# кладёт их в data/lichess_pgn_cache.json в формате
#   { "<username>": { "<time_class>": [ chess.com-совместимые game_data, ... ] } }
#
# Дальше их подхватывает 02_analyze_stockfish.py (v25.7) и анализирует Stockfish'ом.
#
# Запуск:
#   python src/01b_fetch_lichess.py --user-id 2 --time-class bullet
#   python src/01b_fetch_lichess.py --user-id 0 --time-class bullet   # все lichess-пользователи
#
# Правила: §16 (не смешивать time_class), §17 (формулы не здесь), §18 (verify=True).

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.dirname(CURRENT_DIR)
for p in (BASE_DIR, CURRENT_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

import _common
from core.lichess_fetch import fetch_lichess_games_chesscom_format

CACHE_FILE = Path(_common.BASE_DIR) / "data" / "lichess_pgn_cache.json"
MAX_GAMES_DEFAULT = 2000
DAYS_DEFAULT = 365


def _load_cache() -> dict:
    if CACHE_FILE.exists():
        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
        except Exception as e:
            print(f"⚠️ Lichess-кэш повреждён: {e} — начинаем с нуля")
    return {}


def _save_cache(cache: dict) -> None:
    CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = str(CACHE_FILE) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, str(CACHE_FILE))


def _merge_games(old: list[dict], new: list[dict]) -> list[dict]:
    """Объединяет старый и новый списки по url, новые перезаписывают старые."""
    by_url: dict[str, dict] = {}
    for g in old or []:
        u = g.get("url")
        if u:
            by_url[u] = g
    for g in new or []:
        u = g.get("url")
        if u:
            by_url[u] = g
    return list(by_url.values())


def _lichess_users(user_id_arg: int) -> list[dict]:
    if int(user_id_arg) > 0:
        u = _common.get_user_by_id(int(user_id_arg))
        if not u:
            return []
        if str(u.get("provider") or "").lower() != "lichess":
            print(f"⚠️ user_id={user_id_arg} не является lichess-провайдером "
                  f"(provider={u.get('provider')!r}). Пропуск.")
            return []
        return [u]
    # все lichess-провайдеры
    users = _common.get_active_users()
    return [u for u in users if str(u.get("provider") or "").lower() == "lichess"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--user-id", type=int, default=int(os.environ.get("ANALYZE_USER_ID", "0") or 0),
                        help="0 = все lichess-пользователи")
    parser.add_argument("--time-class", type=str, default=os.environ.get("ANALYZE_TIME_CLASS", "bullet"),
                        help="bullet/blitz/rapid/classical/correspondence")
    parser.add_argument("--max", type=int, default=MAX_GAMES_DEFAULT,
                        help="Максимум партий на пользователя (perfType)")
    parser.add_argument("--days", type=int, default=DAYS_DEFAULT,
                        help="Глубина окна в днях")
    parser.add_argument("--token", type=str, default="",
                        help="Опциональный Lichess OAuth token (для приватных партий)")
    args = parser.parse_args()

    tc_wanted = str(args.time_class or "bullet").strip().lower()
    if tc_wanted not in ("bullet", "blitz", "rapid", "classical", "correspondence"):
        tc_wanted = "bullet"

    print("=" * 60)
    print(f" LICHESS FETCH → data/lichess_pgn_cache.json (tc={tc_wanted})")
    print("=" * 60)

    users = _lichess_users(args.user_id)
    if not users:
        print("❌ Нет lichess-пользователей для скачивания.")
        return

    cache = _load_cache()
    total_new = 0

    for u in users:
        uid = int(u["id"])
        username = str(u.get("username") or "").strip()
        if not username:
            print(f"⏭️ user_id={uid}: пустой username — пропуск.")
            continue

        print(f"\n👤 user_id={uid} username={username} tc={tc_wanted}")

        # perfType в Lichess: classical ↔ correspondence различаются.
        perf_type = "classical" if tc_wanted == "correspondence" else tc_wanted

        try:
            new_games = fetch_lichess_games_chesscom_format(
                username=username,
                token=args.token,
                perf_type=perf_type,
                max_games=args.max,
                since_days=args.days,
                rated_only=True,
                with_clocks=True,
            )
        except Exception as e:
            print(f"❌ Ошибка Lichess API: {e}")
            continue

        if not new_games:
            print(f"⚠️ {username}: 0 партий за {args.days} дней (perfType={perf_type}).")
            continue

        per_user = cache.setdefault(username, {})
        old = per_user.get(tc_wanted, []) or []
        merged = _merge_games(old, new_games)
        per_user[tc_wanted] = merged
        cache[username] = per_user
        added = len(merged) - len(old)
        total_new += max(added, 0)

        print(
            f"📊 {username}: загружено {len(new_games)} | "
            f"новых в кэше: {max(added, 0)} | всего в кэше ({tc_wanted}): {len(merged)}"
        )

    _save_cache(cache)

    print(f"\n✅ Lichess-кэш: {CACHE_FILE}")
    print(f"   Пользователей: {len(cache)} | новых партий: {total_new}")
    print("   Дальше: python src/02_analyze_stockfish.py --user-id <uid> --time-class <tc>")


if __name__ == "__main__":
    main()