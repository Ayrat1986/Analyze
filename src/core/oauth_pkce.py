# File: src/core/oauth_pkce.py
# Repo: Ayrat1986/Analyze
# Version: v1.1
# Date: 2026-12-23
# Изменение v1.1: очищен от Markdown-обёртки; это готовый Python-файл.
#
# OAuth 2.0 Authorization Code + PKCE для Lichess и проверка username Chess.com.
# Без паролей, без verify=False, без логирования токенов.
#
# Примечание: модуль не пишет в БД и не знает про Streamlit.
# Его задача — безопасно сформировать PKCE-пару, URL авторизации,
# обменять code на token и получить профиль.

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

LICHESS_AUTHORIZE_URL = "https://lichess.org/oauth"
LICHESS_TOKEN_URL = "https://lichess.org/api/token"
LICHESS_ACCOUNT_URL = "https://lichess.org/api/account"

CHESSCOM_PLAYER_URL = "https://api.chess.com/pub/player/{username}"

USER_AGENT = "ChessAnalytics/1.0 (https://github.com/Ayrat1986/Analyze)"
HTTP_TIMEOUT_SEC = 20


@dataclass(frozen=True)
class PkcePair:
    verifier: str
    challenge: str
    method: str = "S256"


def _b64url_no_pad(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def generate_pkce_pair() -> PkcePair:
    """Генерирует code_verifier (43–128 символов) и S256 code_challenge."""
    verifier = _b64url_no_pad(secrets.token_bytes(64))  # 86 символов
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = _b64url_no_pad(digest)
    return PkcePair(verifier=verifier, challenge=challenge, method="S256")


def generate_state() -> str:
    """Случайный state для защиты от CSRF."""
    return _b64url_no_pad(secrets.token_bytes(32))


def verify_state(expected: str, received: str) -> bool:
    if not expected or not received:
        return False
    return secrets.compare_digest(expected, received)


def build_lichess_auth_url(
    client_id: str,
    redirect_uri: str,
    state: str,
    challenge: str,
    scopes: tuple[str, ...] = ("email:read", "preference:read"),
) -> str:
    """
    Формирует URL авторизации Lichess.
    client_id: идентификатор приложения Lichess (или redirect_uri, если так настроено).
    """
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "scope": " ".join(scopes),
    }
    return f"{LICHESS_AUTHORIZE_URL}?{urllib.parse.urlencode(params)}"


def _http_post_form(url: str, data: dict[str, str]) -> dict[str, Any]:
    body = urllib.parse.urlencode(data).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_SEC) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        # Не логируем тело ответа с потенциальными токенами.
        raise RuntimeError(f"Lichess token endpoint HTTP {exc.code}") from None
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Lichess token endpoint network error: {exc.reason}") from None


def exchange_lichess_code(
    code: str,
    verifier: str,
    client_id: str,
    redirect_uri: str,
) -> dict[str, Any]:
    """
    Обменивает authorization code на access_token.
    Возвращает dict с ключами access_token, token_type, expires_in (если есть).
    Никогда не логируй возвращаемый dict целиком.
    """
    if not code or not verifier:
        raise ValueError("code и verifier обязательны")
    payload = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": client_id,
        "code_verifier": verifier,
    }
    token_data = _http_post_form(LICHESS_TOKEN_URL, payload)
    if not isinstance(token_data, dict) or not token_data.get("access_token"):
        raise RuntimeError("Lichess не вернул access_token")
    return token_data


def _http_get_json(url: str, bearer_token: str | None = None) -> dict[str, Any]:
    headers = {
        "Accept": "application/json",
        "User-Agent": USER_AGENT,
    }
    if bearer_token:
        headers["Authorization"] = f"Bearer {bearer_token}"
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_SEC) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"HTTP {exc.code} для {url}") from None
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Сетевая ошибка: {exc.reason}") from None


def fetch_lichess_account(access_token: str) -> dict[str, Any]:
    """Возвращает профиль Lichess: id, username, ... Без пароля."""
    if not access_token:
        raise ValueError("access_token обязателен")
    data = _http_get_json(LICHESS_ACCOUNT_URL, bearer_token=access_token)
    if not isinstance(data, dict) or not data.get("id"):
        raise RuntimeError("Lichess не вернул профиль")
    return data


def verify_chesscom_username(username: str) -> dict[str, Any]:
    """
    Проверяет существование пользователя Chess.com через публичный API.
    OAuth у Chess.com для сторонних приложений нет — только username.
    """
    clean = (username or "").strip()
    if not clean or len(clean) > 50 or "/" in clean or "?" in clean or "#" in clean:
        raise ValueError("Некорректный username")
    url = CHESSCOM_PLAYER_URL.format(username=urllib.parse.quote(clean, safe=""))
    data = _http_get_json(url)
    if not isinstance(data, dict) or not data.get("username"):
        raise RuntimeError("Chess.com не вернул профиль")
    return {
        "provider": "chesscom",
        "provider_user_id": str(data.get("player_id") or data["username"]),
        "username": str(data["username"]),
        "status": data.get("status"),
    }