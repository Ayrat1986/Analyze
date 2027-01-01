# File: src/01b_fetch_lichess.py
# Repo: Ayrat1986/Analyze
# Version: v1.1
# Date: 2026-12-28
# Изменения v1.1:
#  - Per-user кэш: _common.cache_path(uid, "lichess_pgn_cache.json").
#  - Для OWNER_USER_ID=1 путь остаётся старым (data/lichess_pgn_cache.json).
#  - Добавлен --force (совместимость с CLI/run.py).
# ============================================================
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.dirname(CURRENT_DIR)
for p in (BASE_DIR, CURRENT_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

import _common
from core.lichess_fetch import fetch_lichess_games_chesscom_format

MAX_GAMES_DEFAULT = 2000
DAYS_DEFAULT = 365


def _cache_file_for_user(user_id: int) -> Path:
    return Path(_common.cache_path(int(user_id), "lichess_pgn_cache.json"))


def _load_cache(path: Path) -> dict:
    if path.exists():
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
        except Exception as e:
            print(f"⚠️ Lichess-кэш повреждён ({path}): {e} — начинаем с нуля")
    return {}


def _save_cache(cache: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = str(path) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, str(path))


def _merge_games(old: list[dict], new: list[dict]) -> list[dict]:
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
                        help="Опциональный Lichess OAuth token")
    parser.add_argument("--force", action="store_true",
                        help="Совместимость с run.py; игнорируется")
    args = parser.parse_args()

    tc_wanted = str(args.time_class or "bullet").strip().lower()
    if tc_wanted not in ("bullet", "blitz", "rapid", "classical", "correspondence"):
        tc_wanted = "bullet"

    print("=" * 60)
    print(f" LICHESS FETCH → per-user cache (v1.1, tc={tc_wanted})")
    print("=" * 60)

    users = _lichess_users(args.user_id)
    if not users:
        print("❌ Нет lichess-пользователей для скачивания.")
        return

    total_new_all = 0

    for u in users:
        uid = int(u["id"])
        username = str(u.get("username") or "").strip()
        if not username:
            print(f"⏭️ user_id={uid}: пустой username — пропуск.")
            continue

        cache_file = _cache_file_for_user(uid)
        cache = _load_cache(cache_file)
        print(f"\n👤 user_id={uid} username={username} tc={tc_wanted}")
        print(f"📂 Кэш: {cache_file}")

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
            _save_cache(cache, cache_file)
            continue

        per_user = cache.setdefault(username, {})
        old = per_user.get(tc_wanted, []) or []
        merged = _merge_games(old, new_games)
        per_user[tc_wanted] = merged
        cache[username] = per_user
        added = max(len(merged) - len(old), 0)
        total_new_all += added

        _save_cache(cache, cache_file)
        print(
            f"📊 {username}: загружено {len(new_games)} | "
            f"новых в кэше: {added} | всего в кэше ({tc_wanted}): {len(merged)}"
        )

    print(f"\n✅ Готово. Новых партий всего: {total_new_all}")
    print("   Дальше: python src/02_analyze_stockfish.py --user-id <uid> --time-class <tc>")


if __name__ == "__main__":
    main()
