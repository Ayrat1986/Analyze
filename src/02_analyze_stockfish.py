# File: src/02_analyze_stockfish.py
# Repo: Ayrat1986/Analyze
# Version: v25.9
# Date: 2026-12-26
# Изменения v25.9:
#  - Добавлен --force (принимается из run.py --force, совместимость CLI).
#  - Остальное без изменений (v25.8).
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
    parser.add_argument("--time-class", type=str, default=os.environ.get("ANALYZE_TIME_CLASS
