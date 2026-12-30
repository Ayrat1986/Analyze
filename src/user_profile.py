# File: src/user_profile.py
# Repo: Ayrat1986/Analyze
# Version: v1.0
# Date: 2026-12-30
# Назначение: профиль пользователя для десктоп/мобильного клиента,
# запуск workflow_dispatch через GitHub API и загрузка mobile_snapshot.
#
# ВНИМАНИЕ: в тестовом режиме github_token хранится в data/user_profile.json
# в открытом виде. Для продакшена нужен relay-сервер (токен не на устройстве).
# ============================================================
from __future__ import annotations

import json
import sqlite3
import urllib.error
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "data" / "chess.db"
PROFILE_PATH = BASE_DIR / "data" / "user_profile.json"

_DEFAULT_PROFILE = {
    "username": "",
    "provider": "chesscom",
    "time_class": "bullet",
    "github_token": "",
}


def load_profile() -> dict:
    if PROFILE_PATH.exists():
        try:
            data = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                merged = dict(_DEFAULT_PROFILE)
                for k in _DEFAULT_PROFILE:
                    if k in data:
                        merged[k] = data[k]
                return merged
        except Exception:
            pass
    return dict(_DEFAULT_PROFILE)


def save_profile(profile: dict) -> None:
    PROFILE_PATH.parent.mkdir(parents=True, exist_ok=True)
    PROFILE_PATH.write_text(json.dumps(profile, ensure_ascii=False, indent=2), encoding="utf-8")


def get_profile() -> dict:
    return load_profile()


def set_profile(username: str, provider: str, time_class: str, github_token: str | None = None) -> None:
    prof = load_profile()
    prof["username"] = (username or "").strip()
    prof["provider"] = (provider or "chesscom").strip().lower()
    prof["time_class"] = (time_class or "bullet").strip().lower()
    if github_token is not None:
        prof["github_token"] = github_token.strip()
    save_profile(prof)


def resolve_user_id(username: str, provider: str = "chesscom") -> int | None:
    if not username or not DB_PATH.exists():
        return None
    conn = sqlite3.connect(str(DB_PATH))
    try:
        row = conn.execute(
            "SELECT id FROM users WHERE provider=? AND username=? COLLATE NOCASE",
            ((provider or "chesscom").lower(), username.strip()),
        ).fetchone()
        return int(row[0]) if row else None
    except sqlite3.Error:
        return None
    finally:
        conn.close()


def mobile_snapshot_path(user_id: int, time_class: str) -> Path:
    tc = (time_class or "bullet").strip().lower()
    if int(user_id) == 1:
        return BASE_DIR / "data" / f"mobile_snapshot_{tc}.json"
    return BASE_DIR / "data" / "cache" / f"u{int(user_id)}" / f"mobile_snapshot_{tc}.json"


def load_mobile_snapshot(user_id: int, time_class: str) -> dict:
    p = mobile_snapshot_path(user_id, time_class)
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def trigger_workflow(token: str, username: str, provider: str, time_class: str) -> tuple[bool, str]:
    url = "https://api.github.com/repos/Ayrat1986/Analyze/actions/workflows/update.yml/dispatches"
    payload = {
        "ref": "main",
        "inputs": {
            "username": username,
            "provider": provider,
            "time_class": time_class,
        },
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "User-Agent": "AyratChessAnalyzer/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            if resp.status in (204, 201):
                return True, "Workflow запущен."
            return False, f"HTTP {resp.status}"
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "ignore")[:300]
        return False, f"HTTP {e.code}: {body}"
    except Exception as e:
        return False, str(e)


def download_mobile_snapshot_from_github(user_id: int, time_class: str) -> dict:
    tc = (time_class or "bullet").strip().lower()
    if int(user_id) == 1:
        rel = f"data/mobile_snapshot_{tc}.json"
    else:
        rel = f"data/cache/u{int(user_id)}/mobile_snapshot_{tc}.json"
    url = f"https://raw.githubusercontent.com/Ayrat1986/Analyze/main/{rel}"
    req = urllib.request.Request(url, headers={"User-Agent": "AyratChessAnalyzer/1.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))