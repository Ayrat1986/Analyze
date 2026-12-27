# File: src/02_analyze_stockfish.py
# Repo: Ayrat1986/Analyze
# Version: v26.0
# Date: 2026-12-27
# Изменения v26.0:
#  - --force больше не вызывает полный пересчёт (только совместимость CLI).
#  - Полный пересчёт теперь только через --recalc-all.
#  - Кэш Stockfish снова инкрементальный.
# ============================================================
import argparse
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from importlib import import_module

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)
sys.path.insert(0, SRC_DIR)

import _common
from analysis.constants import DEPTH
from analysis.cache import (
    load_cache, save_cache, game_cache_ok, cache_needs_recalc, CACHE_SCHEMA_VERSION
)
from analysis.game import analyze_game
from analysis.engine_pool import EnginePool

fetch_api = import_module("01_fetch_chess_api")

STOCKFISH_CACHE_FILE = str(_common.BASE_DIR / "data" / "stockfish_cache.json")
LICHESS_CACHE_FILE = str(_common.BASE_DIR / "data" / "lichess_pgn_cache.json")
STOCKFISH_PATH = _common.CONFIG.get("stockfish_path", "")

NUM_ENGINES = 4
THREADS_PER_ENGINE = 1
HASH_MB = 32
SAVE_EVERY = 5


def _cache_key(user_id: int, url: str) -> str:
    uid = int(user_id)
    return url if uid == _common.OWNER_USER_ID else f"u{uid}::{url}"


def _cache_entry_ok(entry, user_id: int) -> bool:
    if not isinstance(entry, dict) or not game_cache_ok(entry):
        return False
    if int(user_id) != _common.OWNER_USER_ID:
        try:
            if int(entry.get("user_id") or 0) != int(user_id):
                return False
        except (TypeError, ValueError):
            return False
    return True


def _analyze_one(pool: EnginePool, game_data: dict, player: str, user_id: int, time_class: str, key: str):
    url = game_data.get("url", "")
    engine = pool.get(timeout=30.0)
    if engine is None:
        return (key, None, "Не удалось взять движок из пула (таймаут)", url, user_id, time_class)

    try:
        result = analyze_game(game_data, engine, player)
        if isinstance(result, dict):
            result["user_id"] = int(user_id)
            result["player"] = player
            tc_raw = game_data.get("time_control") or ""
            if game_data.get("time_class"):
                result["time_class"] = str(game_data["time_class"])
            else:
                result["time_class"] = _common.normalize_time_class(tc_raw, fallback=time_class)
        pool.mark_processed()
        return (key, result, None, url, user_id, time_class)
    except Exception as e:
        return (key, None, str(e), url, user_id, time_class)
    finally:
        pool.put(engine)


def _select_users(user_id_arg: int) -> list[dict]:
    if int(user_id_arg) > 0:
        u = _common.get_user_by_id(int(user_id_arg))
        return [u] if u else []
    return _common.get_active_users()


def _load_lichess_cache() -> dict:
    if not os.path.exists(LICHESS_CACHE_FILE):
        return {}
    try:
        with open(LICHESS_CACHE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception as e:
        print(f"⚠️ Lichess-кэш не прочитан: {e}")
        return {}


def _lichess_games_for_user(
    lcache: dict,
    username: str,
    time_class: str,
    user_id: int,
    require_pgn: bool = True,
) -> list[dict]:
    per_user = lcache.get(username) or {}
    games = per_user.get(time_class) or []
    out = []
    for g in games:
        if require_pgn and not g.get("pgn"):
            continue
        gg = dict(g)
        gg["_user_id"] = int(user_id)
        gg["_time_class"] = time_class
        out.append(gg)
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--user-id", type=int, default=int(os.environ.get("ANALYZE_USER_ID", "0") or 0))
    parser.add_argument("--time-class", type=str, default=os.environ.get("ANALYZE_TIME_CLASS", "bullet"))
    parser.add_argument("--days", type=int, default=fetch_api.DAYS_TO_FETCH)
    parser.add_argument("--max-base", type=int, default=None)
    parser.add_argument("--force", action="store_true",
                        help="Совместимость с run.py; не вызывает полный пересчёт")
    parser.add_argument("--recalc-all", action="store_true",
                        help="Пересчитать все партии, игнорируя кэш Stockfish")
    args = parser.parse_args()

    print("=" * 60)
    print(f" 02_analyze_stockfish.py — Stockfish-анализ (v26.0, tc={args.time_class})")
    print("=" * 60)

    if not os.path.exists(STOCKFISH_PATH):
        print(f"❌ Stockfish не найден: {STOCKFISH_PATH}")
        return

    tc_wanted = str(args.time_class or "bullet").strip().lower()
    if tc_wanted not in _common.VALID_TIME_CLASSES:
        tc_wanted = "bullet"
    max_base = args.max_base if args.max_base is not None else _common.max_base_for_time_class(tc_wanted)

    cache = load_cache(STOCKFISH_CACHE_FILE)
    print(f"📂 В кэше Stockfish уже: {len([k for k in cache if not str(k).startswith('_')])} записей")

    force_recalc = bool(args.recalc_all) or cache_needs_recalc(cache)
    if cache.get("_schema_version") != CACHE_SCHEMA_VERSION:
        force_recalc = True
        print(f"🔄 Версия схемы кэша изменилась ({cache.get('_schema_version')} -> {CACHE_SCHEMA_VERSION}).")
    if force_recalc:
        print("🔄 Запрошен полный пересчёт Stockfish.")

    users = _select_users(args.user_id)
    if not users:
        print("❌ Нет пользователей для анализа.")
        return

    lcache = _load_lichess_cache()

    tasks = []
    skipped_total = 0
    no_pgn_total = 0

    for user in users:
        uid = int(user["id"])
        provider = str(user.get("provider", "")).lower()
        username = str(user.get("username") or "").strip()
        if not username:
            print(f"⏭️ user_id={uid}: пустой username — пропуск.")
            continue

        if provider == "lichess":
            games_all = _lichess_games_for_user(
                lcache, username, tc_wanted, uid, require_pgn=False
            )
        elif provider in ("local", "chesscom"):
            games_all = fetch_api.get_games_from_cache(
                player=username,
                days=args.days,
                time_class=tc_wanted,
                max_base=max_base,
                require_pgn=False,
                user_id=uid,
            )
        else:
            print(f"⏭️ user_id={uid}: неподдерживаемый provider={provider!r} — пропуск.")
            continue

        games_no_pgn = [g for g in games_all if not g.get("pgn")]
        games_with_pgn = [g for g in games_all if g.get("pgn")]
        no_pgn_total += len(games_no_pgn)

        print(
            f"👤 user_id={uid} ({provider}, {username}): загружено {len(games_all)}, "
            f"с PGN {len(games_with_pgn)}, без PGN {len(games_no_pgn)}"
        )

        to_analyze = []
        skipped_ok = 0
        for g in games_with_pgn:
            url = g.get("url", "")
            if not url:
                continue
            key = _cache_key(uid, url)
            if not force_recalc and key in cache and _cache_entry_ok(cache[key], uid):
                skipped_ok += 1
                continue
            to_analyze.append((uid, username, tc_wanted, g, key))

        skipped_total += skipped_ok
        print(f"   🎯 к анализу: {len(to_analyze)} | ⏩ в кэше: {skipped_ok}")
        tasks.extend(to_analyze)

    print(f"\n🎯 Итого к анализу: {len(tasks)} | пропущено (в кэше): {skipped_total} | без PGN: {no_pgn_total}")

    if not tasks:
        print("✅ Все партии с PGN уже в кэше Stockfish. Нечего делать.")
        return

    print(f"\n🚀 Запуск {NUM_ENGINES} движков Stockfish (Hash {HASH_MB}MB)...")
    try:
        pool = EnginePool(
            STOCKFISH_PATH,
            size=NUM_ENGINES,
            threads_per_engine=THREADS_PER_ENGINE,
            hash_mb=HASH_MB,
        )
    except RuntimeError as e:
        print(f"❌ {e}")
        return

    new_count = 0
    errors = 0
    total = len(tasks)
    start_time = time.time()
    last_save = 0

    try:
        with ThreadPoolExecutor(max_workers=NUM_ENGINES) as executor:
            futures = {
                executor.submit(_analyze_one, pool, g, username, uid, tc, key): (uid, username, g)
                for (uid, username, tc, g, key) in tasks
            }

            for i, future in enumerate(as_completed(futures), 1):
                key, result, error, url, uid, tc = future.result()

                if error:
                    errors += 1
                    print(f"  {i}/{total}: ❌ user={uid} {url[-30:]} — {error}")
                    continue

                cache[key] = result
                new_count += 1

                acpl_val = result.get('acpl', 0)
                elapsed = time.time() - start_time
                avg_per_game = elapsed / i
                eta = avg_per_game * (total - i)
                print(
                    f"  {i}/{total}: ✅ user={uid} ACPL {acpl_val:.0f} | "
                    f"ETA {eta/60:.1f} мин (ср. {avg_per_game:.1f} сек/партия)"
                )

                if i - last_save >= SAVE_EVERY:
                    cache["_schema_version"] = CACHE_SCHEMA_VERSION
                    save_cache(STOCKFISH_CACHE_FILE, cache)
                    last_save = i

    except KeyboardInterrupt:
        print("\n⚠️ Прервано пользователем. Сохраняю что есть...")
    finally:
        cache["_schema_version"] = CACHE_SCHEMA_VERSION
        save_cache(STOCKFISH_CACHE_FILE, cache)
        pool.close()

    elapsed_total = time.time() - start_time
    print(f"\n✅ Готово за {elapsed_total/60:.1f} мин. Кэш: {STOCKFISH_CACHE_FILE}")
    print(f"   Новых проанализировано: {new_count}, ошибок: {errors}")
    if tasks:
        print(f"   Средняя скорость: {elapsed_total/len(tasks):.2f} сек/партия")


if __name__ == "__main__":
    main()
