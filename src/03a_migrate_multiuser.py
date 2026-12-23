# File: src/03a_migrate_multiuser.py
# Repo: Ayrat1986/Analyze
# Version: v1.0
# Date: 2026-12-23
#
# Идемпотентная миграция data/chess.db под мультипользовательский режим:
#   - таблица users (local / lichess / chesscom);
#   - владелец id=1 (provider='local') для существующих данных Айрата;
#   - user_id INTEGER NOT NULL DEFAULT 1 во все пользовательские таблицы;
#   - time_class TEXT NOT NULL DEFAULT 'bullet' в games (+ бэкфилл по time_control);
#   - индексы под фильтры (user_id, time_class, end_time);
#   - таблица schema_migrations (идемпотентность).
#
# Правила проекта:
#   - не используем INSERT OR REPLACE INTO games (§20);
#   - не трогаем формулы/пороги (§17, §23);
#   - 1+0 (bullet) и 3+2 (blitz) остаются раздельными через time_class (§16).
#
# Запуск:
#   python src/03a_migrate_multiuser.py --db data/chess.db --dry-run
#   python src/03a_migrate_multiuser.py --db data/chess.db
#   python src/03a_migrate_multiuser.py --db data/chess.db --no-backup
#
# Примечание: скрипт работает с локальным SQLite (chess.db).
# Если Turso/libSQL обновляется из chess.db отдельным экспортом — миграция
# применится к нему при следующей синхронизации. Если Turso ведётся напрямую,
# выполните тот же DDL/бэкфилл на Turso.

from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

MIGRATION_ID = "001_multiuser_time_class"
OWNER_USER_ID = 1
DEFAULT_TIME_CLASS = "bullet"
USER_SCOPED_TABLES = (
    "games",
    "blunders",
    "monitoring_log",
    "checkins",
    "trainer_progress",
    "sparring_games",
    "ui_snapshots",
)
BACKUP_KEEP = 5


def _log(msg: str) -> None:
    print(f"[migrate_multiuser] {msg}", flush=True)


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return bool(row)


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    if not _table_exists(conn, table):
        return set()
    return {str(r[1]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def _add_column_if_missing(
    conn: sqlite3.Connection, table: str, column: str, ddl: str
) -> bool:
    if not _table_exists(conn, table):
        return False
    if column in _columns(conn, table):
        return False
    conn.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")
    return True


def _ensure_schema_migrations(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            id TEXT PRIMARY KEY,
            applied_at INTEGER NOT NULL,
            notes TEXT
        )
        """
    )


def _is_applied(conn: sqlite3.Connection, migration_id: str) -> bool:
    if not _table_exists(conn, "schema_migrations"):
        return False
    row = conn.execute(
        "SELECT 1 FROM schema_migrations WHERE id = ?", (migration_id,)
    ).fetchone()
    return bool(row)


def _mark_applied(conn: sqlite3.Connection, migration_id: str, notes: str) -> None:
    conn.execute(
        """
        INSERT INTO schema_migrations (id, applied_at, notes)
        VALUES (?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            applied_at = excluded.applied_at,
            notes = excluded.notes
        """,
        (migration_id, int(time.time()), notes),
    )


def _prune_backups(backup_dir: Path, keep: int = BACKUP_KEEP) -> None:
    if not backup_dir.exists():
        return
    files = sorted(
        backup_dir.glob("chess_pre_multiuser_*.db"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for old in files[keep:]:
        try:
            old.unlink()
        except OSError:
            pass


def _backup_db(db_path: Path, backup_dir: Path) -> Path | None:
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    dst = backup_dir / f"chess_pre_multiuser_{stamp}.db"
    src = sqlite3.connect(str(db_path), timeout=30)
    try:
        # Безопасный онлайн-бэкап SQLite (учитывает WAL).
        src.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        out = sqlite3.connect(str(dst))
        try:
            src.backup(out)
            out.commit()
        finally:
            out.close()
    finally:
        src.close()
    _prune_backups(backup_dir)
    return dst


def _ensure_owner_user(conn: sqlite3.Connection, username: str) -> int:
    now = int(time.time())
    row = conn.execute(
        "SELECT id FROM users WHERE provider = 'local' AND provider_user_id = 'owner'"
    ).fetchone()
    if row:
        return int(row[0])

    row1 = conn.execute("SELECT id FROM users WHERE id = ?", (OWNER_USER_ID,)).fetchone()
    if not row1:
        conn.execute(
            """
            INSERT INTO users (id, provider, provider_user_id, username, created_at, last_seen_at)
            VALUES (?, 'local', 'owner', ?, ?, ?)
            ON CONFLICT(provider, provider_user_id) DO UPDATE SET
                username = excluded.username,
                last_seen_at = excluded.last_seen_at
            """,
            (OWNER_USER_ID, username, now, now),
        )
        return OWNER_USER_ID

    conn.execute(
        """
        INSERT INTO users (provider, provider_user_id, username, created_at, last_seen_at)
        VALUES ('local', 'owner', ?, ?, ?)
        ON CONFLICT(provider, provider_user_id) DO UPDATE SET
            username = excluded.username,
            last_seen_at = excluded.last_seen_at
        """,
        (username, now, now),
    )
    row = conn.execute(
        "SELECT id FROM users WHERE provider = 'local' AND provider_user_id = 'owner'"
    ).fetchone()
    return int(row[0]) if row else OWNER_USER_ID


def _parse_base_seconds(tc: str | None) -> int | None:
    if not tc:
        return None
    s = str(tc).strip().lower()
    if not s:
        return None
    if s.endswith("s"):
        try:
            return int(float(s[:-1]))
        except ValueError:
            return None
    if "+" in s:
        base_part = s.split("+", 1)[0]
    else:
        base_part = s
    try:
        val = float(base_part)
    except ValueError:
        return None
    # Если значение похоже на минуты (1, 2, 3, 5, 10), переводим в секунды
    if val < 60:
        return int(val * 60)
    return int(val)


def _time_class_from_control(tc: str | None) -> str:
    base = _parse_base_seconds(tc)
    if base is None:
        return DEFAULT_TIME_CLASS
    if base < 180:
        return "bullet"
    if base < 600:
        return "blitz"
    if base < 1800:
        return "rapid"
    return "correspondence"


def _backfill_time_class(conn: sqlite3.Connection) -> int:
    if not _table_exists(conn, "games"):
        return 0
    cols = _columns(conn, "games")
    if "time_class" not in cols:
        return 0
    has_tc = "time_control" in cols
    rows = conn.execute(
        "SELECT rowid, time_control, time_class FROM games" if has_tc
        else "SELECT rowid, NULL, time_class FROM games"
    ).fetchall()
    changed = 0
    for rowid, tc, cur_class in rows:
        new_class = _time_class_from_control(tc)
        if not cur_class or str(cur_class).strip() == "" or str(cur_class) != new_class:
            conn.execute(
                "UPDATE games SET time_class = ? WHERE rowid = ?",
                (new_class, rowid),
            )
            changed += 1
    return changed


def migrate(
    db_path: Path,
    dry_run: bool = False,
    no_backup: bool = False,
    owner_username: str = "Ayrat_1986",
) -> dict[str, Any]:
    if not db_path.exists():
        raise FileNotFoundError(f"Файл базы не найден: {db_path}")

    backup_path: Path | None = None
    if not dry_run and not no_backup:
        backup_path = _backup_db(db_path, db_path.parent / "backup")
        _log(f"backup: {backup_path}")

    conn = sqlite3.connect(str(db_path), timeout=30)
    conn.row_factory = sqlite3.Row
    added: list[str] = []
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("BEGIN IMMEDIATE")

        _ensure_schema_migrations(conn)
        already = _is_applied(conn, MIGRATION_ID)

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                provider TEXT NOT NULL CHECK (provider IN ('local', 'lichess', 'chesscom')),
                provider_user_id TEXT NOT NULL,
                username TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                last_seen_at INTEGER,
                UNIQUE (provider, provider_user_id)
            )
            """
        )

        owner_id = _ensure_owner_user(conn, owner_username)
        _log(f"owner_user_id={owner_id} already_applied={already}")

        # user_id во все пользовательские таблицы
        for table in USER_SCOPED_TABLES:
            if _add_column_if_missing(
                conn, table, "user_id", "user_id INTEGER NOT NULL DEFAULT 1"
            ):
                added.append(f"{table}.user_id")

        # time_class в games + time_control если вдруг отсутствует
        if _add_column_if_missing(
            conn, "games", "time_class",
            "time_class TEXT NOT NULL DEFAULT 'bullet'",
        ):
            added.append("games.time_class")

        if _add_column_if_missing(conn, "games", "time_control", "time_control TEXT"):
            added.append("games.time_control")

        # Бэкфилл user_id в blunders по game_url (если есть games.url)
        if _table_exists(conn, "blunders") and _table_exists(conn, "games"):
            conn.execute(
                """
                UPDATE blunders
                SET user_id = COALESCE(
                    (SELECT g.user_id FROM games g WHERE g.url = blunders.game_url LIMIT 1),
                    1
                )
                WHERE user_id IS NULL OR user_id = 0
                """
            )

        # Бэкфилл time_class по time_control
        tc_changed = _backfill_time_class(conn)
        _log(f"time_class backfilled rows: {tc_changed}")

        # Индексы
        indexes = [
            ("idx_users_provider_uid", "users(provider, provider_user_id)"),
            ("idx_games_user_time_end", "games(user_id, time_class, end_time)"),
            ("idx_games_user_url", "games(user_id, url)"),
            ("idx_blunders_user_game", "blunders(user_id, game_url)"),
            ("idx_monitoring_user_date", "monitoring_log(user_id, date)"),
            ("idx_checkins_user_date", "checkins(user_id, date)"),
            ("idx_trainer_user_hash", "trainer_progress(user_id, task_hash)"),
            ("idx_sparring_user_time", "sparring_games(user_id, played_at)"),
        ]
        made_indexes: list[str] = []
        for idx_name, cols_sql in indexes:
            table_name = cols_sql.split("(", 1)[0].strip()
            if not _table_exists(conn, table_name):
                continue
            conn.execute(f"CREATE INDEX IF NOT EXISTS {idx_name} ON {cols_sql}")
            made_indexes.append(idx_name)

        games_cnt = (
            int(conn.execute("SELECT COUNT(*) FROM games").fetchone()[0])
            if _table_exists(conn, "games") else 0
        )
        blunders_cnt = (
            int(conn.execute("SELECT COUNT(*) FROM blunders").fetchone()[0])
            if _table_exists(conn, "blunders") else 0
        )

        notes = (
            f"added={len(added)}; indexes={len(made_indexes)}; "
            f"tc_backfilled={tc_changed}; owner={owner_id}"
        )
        _mark_applied(conn, MIGRATION_ID, notes)

        if dry_run:
            conn.rollback()
            _log("dry-run: rollback (изменения не сохранены)")
            backup_path = None
        else:
            conn.commit()
            try:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.Error:
                pass
            _log("commit: ok")

        return {
            "ok": True,
            "dry_run": dry_run,
            "db": str(db_path),
            "backup": str(backup_path) if backup_path else None,
            "owner_user_id": owner_id,
            "added_columns": added,
            "indexes": made_indexes,
            "games": games_cnt,
            "blunders": blunders_cnt,
            "time_class_changed": tc_changed,
            "already_applied": already,
        }
    except Exception as exc:
        try:
            conn.rollback()
        except sqlite3.Error:
            pass
        _log(f"ERROR: {exc}")
        raise
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Идемпотентная миграция chess.db под multi-user + time_class"
    )
    parser.add_argument("--db", default="data/chess.db", help="Путь к chess.db")
    parser.add_argument("--dry-run", action="store_true", help="Показать без сохранения")
    parser.add_argument("--no-backup", action="store_true", help="Не делать бэкап")
    parser.add_argument(
        "--owner-username", default="Ayrat_1986",
        help="Username владельца (id=1, provider='local')",
    )
    args = parser.parse_args(argv)
    try:
        res = migrate(
            Path(args.db),
            dry_run=args.dry_run,
            no_backup=args.no_backup,
            owner_username=args.owner_username,
        )
        _log(f"result: {res}")
        return 0
    except Exception as exc:
        _log(f"FAILED: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())