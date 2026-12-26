# File: web_dashboard/pages/17_Login.py
# Repo: Ayrat1986/Analyze
# Version: v1.0
# Date: 2026-12-26
#
# Streamlit-страница входа через Lichess (OAuth 2.0 Authorization Code + PKCE).
# Без хранения паролей; access_token живёт только в st.session_state
# (OAuth PKCE не требует client_secret).
#
# Требования:
#  - В .streamlit/secrets.toml (или в st.secrets на Streamlit Cloud) добавь:
#       [lichess]
#       client_id = "<твой client_id или redirect_uri>"
#       redirect_uri = "https://<твой-домен>/17_Login"   # должен совпадать с Lichess
#  - Модуль src/core/oauth_pkce.py уже есть (v1.0).
#
# Использование:
#  - После коллбэка Lichess возвращает code+state в query params.
#  - Страница проверяет state, обменивает code на access_token (PKCE),
#    получает профиль (id, username) и кладёт в session_state:
#       lichess_access_token, lichess_username, lichess_user_id
#  - В БД users автоматически регистрируется пользователь (provider='lichess')
#    и берётся его user_id.
#
# После входа активный user_id/time_class для дашборда:
#   set_active_user_id(uid); set_active_time_class("bullet")   # из utils.db
# ============================================================
from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path

import streamlit as st

# Пути проекта (аналогично web_dashboard/utils/db.py)
_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_SRC_DIR = _PROJECT_ROOT / "src"
for p in (str(_SRC_DIR), str(_PROJECT_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from core.oauth_pkce import (  # noqa: E402
    generate_pkce_pair,
    generate_state,
    build_lichess_auth_url,
    exchange_lichess_code,
    fetch_lichess_account,
)
from core.user_scope import resolve_user_id  # noqa: E402

DB_FILE = str(_PROJECT_ROOT / "data" / "chess.db")


def _secrets_lichess():
    try:
        sec = st.secrets.get("lichess", {})
    except Exception:
        sec = {}
    client_id = (
        sec.get("client_id")
        or os.environ.get("LICHESS_CLIENT_ID")
        or ""
    )
    redirect_uri = (
        sec.get("redirect_uri")
        or os.environ.get("LICHESS_REDIRECT_URI")
        or ""
    )
    return str(client_id).strip(), str(redirect_uri).strip()


def _db_conn():
    return sqlite3.connect(DB_FILE)


def _register_and_get_user_id(username: str, provider_user_id: str) -> int:
    conn = _db_conn()
    try:
        uid = resolve_user_id(conn, "lichess", str(provider_user_id), username)
        conn.commit()
        return uid
    finally:
        conn.close()


def _clear_oauth_state():
    for k in ("lichess_state", "lichess_verifier", "lichess_client_id", "lichess_redirect_uri"):
        st.session_state.pop(k, None)


def _handle_callback():
    """Обрабатывает возврат от Lichess (query params ?code=...&state=...)."""
    params = st.query_params
    code = (params.get("code") or "").strip() if hasattr(params, "get") else ""
    state = (params.get("state") or "").strip() if hasattr(params, "get") else ""

    if not code and not state:
        return

    expected_state = st.session_state.get("lichess_state") or ""
    verifier = st.session_state.get("lichess_verifier") or ""
    client_id = st.session_state.get("lichess_client_id") or ""
    redirect_uri = st.session_state.get("lichess_redirect_uri") or ""

    if not expected_state or not verifier or not client_id or not redirect_uri:
        st.error("Сессия OAuth истекла. Нажми «Войти через Lichess» заново.")
        _clear_oauth_state()
        return

    if state != expected_state:
        st.error("State не совпадает (возможна CSRF). Начни вход заново.")
        _clear_oauth_state()
        return

    try:
        with st.spinner("Обмен кода на токен Lichess..."):
            token_data = exchange_lichess_code(code, verifier, client_id, redirect_uri)
            access_token = str(token_data.get("access_token") or "")
            if not access_token:
                raise RuntimeError("Lichess не вернул access_token")
            with st.spinner("Чтение профиля Lichess..."):
                account = fetch_lichess_account(access_token)
    except Exception as e:
        st.error(f"Ошибка OAuth: {e}")
        _clear_oauth_state()
        return

    username = str(account.get("username") or account.get("id") or "").strip()
    provider_user_id = str(account.get("id") or username).strip()
    if not username:
        st.error("Lichess не вернул username.")
        _clear_oauth_state()
        return

    st.session_state["lichess_access_token"] = access_token
    st.session_state["lichess_username"] = username
    st.session_state["lichess_user_id"] = provider_user_id

    try:
        uid = _register_and_get_user_id(username, provider_user_id)
    except Exception as e:
        st.warning(f"Пользователь получен, но запись в БД не удалась: {e}")
        uid = None

    if uid is not None:
        st.session_state["user_id"] = int(uid)
        st.session_state["time_class"] = st.session_state.get("time_class") or "bullet"

    _clear_oauth_state()
    try:
        st.query_params.clear()
    except Exception:
        pass

    st.success(f"Вход выполнен: {username} (user_id={uid if uid is not None else '—'})")
    st.rerun()


def main():
    st.set_page_config(page_title="Вход через Lichess", page_icon="🔑", layout="centered")
    st.title("🔑 Вход через Lichess")

    client_id, redirect_uri = _secrets_lichess()

    # 1. Обработка callback от Lichess
    _handle_callback()

    # 2. Если уже вошли
    if st.session_state.get("lichess_access_token"):
        st.info(
            f"Уже выполнен вход: **{st.session_state.get('lichess_username', '?')}**"
        )
        if st.button("Выйти"):
            for k in ("lichess_access_token", "lichess_username", "lichess_user_id"):
                st.session_state.pop(k, None)
            st.success("Вы вышли.")
            st.rerun()
        return

    # 3. Проверка конфигурации
    if not client_id or not redirect_uri:
        st.error(
            "Не задан `client_id` или `redirect_uri` для Lichess OAuth.\n\n"
            "Добавь в `.streamlit/secrets.toml`:\n"
            "```toml\n"
            "[lichess]\n"
            "client_id = \"<твой_id_или_redirect_uri>\"\n"
            "redirect_uri = \"https://<твой-домен>/17_Login\"\n"
            "```"
        )
        return

    st.write(
        "Вход через Lichess использует **OAuth 2.0 Authorization Code + PKCE**. "
        "Пароль Lichess никуда не отправляется и не сохраняется."
    )
    st.write(
        "После входа твои партии можно скачать через `src/01b_fetch_lichess.py` "
        "и проанализировать `02_analyze_stockfish.py`."
    )

    # 4. Кнопка запуска OAuth
    if st.button("🔗 Войти через Lichess", type="primary"):
        pkce = generate_pkce_pair()
        state = generate_state()

        st.session_state["lichess_state"] = state
        st.session_state["lichess_verifier"] = pkce.verifier
        st.session_state["lichess_client_id"] = client_id
        st.session_state["lichess_redirect_uri"] = redirect_uri

        auth_url = build_lichess_auth_url(
            client_id=client_id,
            redirect_uri=redirect_uri,
            state=state,
            challenge=pkce.challenge,
        )
        st.markdown(f"[Перейти к авторизации Lichess →]({auth_url})")
        st.caption(
            "Если кнопка не открывается автоматически — нажми ссылку выше. "
            "После подтверждения Lichess вернёт тебя на эту страницу."
        )


if __name__ == "__main__":
    main()