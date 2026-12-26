# File: src/core/lichess_fetch.py
# Repo: Ayrat1986/Analyze
# Version: v1.0
# Date: 2026-12-26
#
# Скачивание партий с Lichess API (NDJSON) и конвертация в формат,
# совместимый с chess.com game_data (white/black/url/pgn/time_control/end_time).
#
# Ключевые отличия от Chess.com:
#  - Lichess отдаёт time_control в секундах ("60+0", "10+0", "180+2").
#    Конвертируем в привычный вид: base < 60 → "<base>s"; иначе "<base//60>+<inc>".
#    (Иначе parse_time_control_strict воспримет "10+0" как 10 минут = 600 сек.)
#  - token не обязателен: публичные партии доступны без OAuth.
#  - NDJSON: одна строка = одна партия (json с полем "pgn" и метаданными).
#
# Правила: §17 (формулы не здесь), §18 (без verify=False), §19 (Stockfish не здесь).

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any, Iterable

LICHESS_GAMES_URL = "https://lichess.org/api/games/user/{username}"
USER_AGENT = "ChessAnalytics/1.0 (https://github.com/Ayrat1986/Analyze)"
HTTP_TIMEOUT_SEC = 30
MAX_GAMES_DEFAULT = 2000

# Lichess perfType ↔ наш time_class
LICHESS_PERF_MAP = {
    "bullet": "bullet",
    "blitz": "blitz",
    "rapid": "rapid",
    "classical": "correspondence",
    "correspondence": "correspondence",
}


def _to_chesscom_time_control(tc: str | None) -> str:
    """
    Lichess time_control ("60+0", "10+0", "180+2") → chess.com-совместимый вид.
    60 сек → "1+0"; 30 сек → "30s"; 10 сек → "10s"; 180+2 → "3+2".
    """
    if not tc:
        return "unknown"
    s = str(tc).strip()
    if "+" not in s:
        return s
    try:
        base_s, inc_s = s.split("+", 1)
        base = int(base_s)
        inc = int(inc_s or 0)
    except ValueError:
        return s
    if base < 60:
        return f"{base}s"
    return f"{base // 60}+{inc}"


def _title_to_lower(val: Any) -> str:
    return str(val or "").strip().lower()


def lichess_game_to_chesscom_format(game: dict[str, Any], my_username: str) -> dict[str, Any] | None:
    """
    Преобразует один NDJSON-объект Lichess в структуру, совместимую с chess.com
    game_data (которую ожидает analysis.game.analyze_game).
    """
    pgn = game.get("pgn")
    if not pgn:
        return None

    white = str(game.get("players", {}).get("white", {}).get("user", {}).get("name") or "")
    black = str(game.get("players", {}).get("black", {}).get("user", {}).get("name") or "")
    if not white or not black:
        # Иногда игра в режиме AI — user пустой
        white = str(game.get("players", {}).get("white", {}).get("aiLevel") or "AI")
        black = str(game.get("players", {}).get("black", {}).get("aiLevel") or "AI")

    # Рейтинги
    try:
        white_rating = int(game.get("players", {}).get("white", {}).get("rating") or 0)
    except (TypeError, ValueError):
        white_rating = 0
    try:
        black_rating = int(game.get("players", {}).get("black", {}).get("rating") or 0)
    except (TypeError, ValueError):
        black_rating = 0

    # Время окончания
    created_at = game.get("createdAt") or 0
    last_move_at = game.get("lastMoveAt") or created_at
    end_time = int(last_move_at / 1000) if last_move_at else 0

    # URL
    game_id = str(game.get("id") or "")
    url = f"https://lichess.org/{game_id}" if game_id else ""

    # time_class
    perf = str(game.get("perf") or game.get("speed") or "").lower()
    time_class = LICHESS_PERF_MAP.get(perf, "bullet")

    # time_control
    raw_tc = game.get("clock")
    if isinstance(raw_tc, dict):
        tc_str = f"{int(raw_tc.get('initial', 0))}+{int(raw_tc.get('increment', 0))}"
    else:
        tc_str = "unknown"
    time_control = _to_chesscom_time_control(tc_str)

    return {
        "url": url,
        "pgn": pgn,
        "end_time": end_time,
        "time_control": time_control,
        "time_class": time_class,
        "white": {"username": white, "rating": white_rating},
        "black": {"username": black, "rating": black_rating},
        "_provider": "lichess",
        "_my_username": my_username,
    }


def fetch_lichess_games_ndjson(
    username: str,
    token: str = "",
    perf_type: str = "bullet",
    max_games: int = MAX_GAMES_DEFAULT,
    since_days: int = 365,
    rated_only: bool = True,
    with_clocks: bool = True,
    timeout_sec: int = HTTP_TIMEOUT_SEC,
) -> Iterable[dict[str, Any]]:
    """
    Генератор: качает NDJSON с Lichess API и отдаёт dict-объекты партий.
    perf_type: "bullet" | "blitz" | "rapid" | "classical" | "correspondence"
    """
    username = str(username or "").strip()
    if not username:
        raise ValueError("username обязателен")

    since_ms = int((datetime.now(timezone.utc).timestamp() - since_days * 86400) * 1000)

    params = {
        "max": int(max_games),
        "since": since_ms,
        "perfType": perf_type,
        "rated": "true" if rated_only else "false",
        "clocks": "true" if with_clocks else "false",
        "opening": "true",
        "moves": "true",
        "pgnInJson": "true",
        "sort": "dateDesc",
    }
    url = LICHESS_GAMES_URL.format(username=urllib.parse.quote(username, safe=""))
    full_url = f"{url}?{urllib.parse.urlencode(params)}"

    headers = {
        "Accept": "application/x-ndjson",
        "User-Agent": USER_AGENT,
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    req = urllib.request.Request(full_url, headers=headers, method="GET")
    try:
        resp = urllib.request.urlopen(req, timeout=timeout_sec)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Lichess games API HTTP {e.code} для {username}") from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"Lichess games API network error: {e.reason}") from None

    with resp:
        for raw_line in resp:
            if isinstance(raw_line, bytes):
                line = raw_line.decode("utf-8", errors="replace").strip()
            else:
                line = str(raw_line).strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            yield obj


def fetch_lichess_games_chesscom_format(
    username: str,
    token: str = "",
    perf_type: str = "bullet",
    max_games: int = MAX_GAMES_DEFAULT,
    since_days: int = 365,
    rated_only: bool = True,
    with_clocks: bool = True,
) -> list[dict[str, Any]]:
    """
    Возвращает список партий в chess.com-совместимом формате.
    Готово для analyze_game(...) в 02_analyze_stockfish.
    """
    out: list[dict[str, Any]] = []
    for g in fetch_lichess_games_ndjson(
        username=username,
        token=token,
        perf_type=perf_type,
        max_games=max_games,
        since_days=since_days,
        rated_only=rated_only,
        with_clocks=with_clocks,
    ):
        converted = lichess_game_to_chesscom_format(g, username)
        if converted:
            out.append(converted)
    return out