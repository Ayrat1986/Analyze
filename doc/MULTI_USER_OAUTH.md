<!-- File: docs/MULTI_USER_OAUTH.md -->
<!-- Repo: Ayrat1986/Analyze -->
<!-- Version: v1.1 -->
<!-- Date: 2026-12-23 -->
<!-- Изменение v1.1: восстановлен полный документ (разделы 1–7), закрыты code-блоки. -->

# Публичная платформа: мультипользовательский режим, OAuth и приватность

Цель: любой пользователь может подключить свой аккаунт Chess.com или Lichess,
получить аналитику по своим партиям с разным контролем времени, оставить
обратную связь. Проект бесплатный; донаты — добровольные, без платных функций.

## 1. Принципы

1. **Личный контур Айрата (1+0 bullet) не ломаем.** Личные отчёты и Кодекс Пули
   остаются как есть. Мультипользовательский режим — отдельный слой поверх той же
   базы и тех же формул из `src/core/метрики.py`.
2. **Не смешивать контроли времени в одном отчёте.** Каждый отчёт/дашборд
   фильтруется по `user_id` и `time_class` (`bullet`, `blitz`, `rapid`, `correspondence`).
   Это соответствует `PROJECT_RULES §16`: 1+0 и 3+2 не смешиваются.
3. **Формулы и пороги — единый источник.** `game_rating`, `speed_rating`,
   `aggression_rating`, `state_rating`, `combined_rating`, `perf_rating` берутся
   только из `src/core/метрики.py`; пороги — из `data/пороги.json` через `core/пороги.py`.
4. **Никаких паролей.** Мы не храним пароли Chess.com/Lichess. Для Lichess —
   OAuth 2.0 Authorization Code + PKCE. Для Chess.com — публичный API по username
   (у Chess.com нет открытого OAuth для сторонних приложений).

## 2. Аутентификация провайдеров

### 2.1 Lichess (OAuth 2.0 + PKCE)

- Authorize endpoint: `https://lichess.org/oauth`
- Token endpoint: `https://lichess.org/api/token`
- Профиль: `GET https://lichess.org/api/account` (Bearer token)
- Партии: `GET https://lichess.org/api/games/user/{username}` (NDJSON, параметры `since`, `until`, `max`, `perfType`, `rated`, `clocks`)
- PKCE обязателен: `code_verifier` (43–128 символов), `code_challenge = BASE64URL(SHA256(verifier))`, `code_challenge_method=S256`.
- `state` — случайная строка ≥ 32 байт, сверяется через `secrets.compare_digest`.
- `redirect_uri` — фиксированный, зарегистрированный в приложении Lichess; никаких wildcard.
- Токен хранится только на сервере/в зашифрованном хранилище сессии. В браузер/URL не попадает.
- Логи: никогда не пишем `access_token`, `refresh_token`, `code`, `code_verifier`.

### 2.2 Chess.com (публичный API)

- OAuth для сторонних приложений Chess.com не предоставляет.
- Используем `https://api.chess.com/pub/player/{username}` и
  `https://api.chess.com/pub/player/{username}/games/archives`.
- Обязателен осмысленный `User-Agent` (требование Chess.com API).
- Пользователь вводит username; мы проверяем существование и сохраняем только
  `provider_user_id`/`username`.
- Приватные партии Chess.com недоступны — честно показываем это в UI.

## 3. Модель данных (Turso / SQLite / libSQL)

Turso — это libSQL (SQLite-совместимая), поэтому **нативного RLS как в PostgreSQL нет**.
Изоляция достигается на уровне слоя доступа к данным (DAO) и обязательных фильтров.

### 3.1 Таблица users

```sql
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider TEXT NOT NULL CHECK (provider IN ('lichess', 'chesscom')),
    provider_user_id TEXT NOT NULL,
    username TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    last_seen_at INTEGER,
    UNIQUE (provider, provider_user_id)
);