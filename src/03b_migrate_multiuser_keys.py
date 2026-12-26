# File: src/03b_migrate_multiuser_keys.py
# Repo: Ayrat1986/Analyze
# Version: v1.1
# Date: 2026-12-26
# Изменения v1.1:
#  - Default --db и backup-директория берутся от _common.BASE_DIR.
#    Скрипт работает из любого CWD (в т.ч. из src/).
#  - Остальное без изменений (v1.0).
#
# Идемпотентная миграция составных ключей для мультипользовательского режима:
#   - games: PK (user_id, url) вместо url;
#   - blunders: FK (user_id, game_url) REFERENCES games(user_id, url);
#   - checkins: PK (user_id, date) вместо date UNIQUE;
#   - trainer_progress: UNIQUE (user_id, task_hash) вместо task_hash UNIQUE;
#   - ui_snapshots (если есть): PK (user_id, snapshot_key);
#   - sparring_games (если есть): добавить user_id, если нет.
#
# Правила:
#   - не трогаем формулы/пороги (§17, §23);
#   - ON CONFLICT-логика в 03_migrate_sqlite.py уже переведена на (user_id, url);
#   - PRAGMA foreign_keys = OFF на время пересборки, ON после;
#   - проверка через schema_migrations (id='002_multiuser_composite_keys').
#
# Запуск:
#   python src/03b_migrate_multiuser_keys.py --db data/chess.db --dry-run
#   python src/03b_migrate_multiuser_keys.py --db data/chess.db
#   python src/03b_migrate_multiuser_keys.py --db data/chess.db --no-backup

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

_BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SRC_DIR = os.path.dirname(os.path.abspath(__file__))
for _p in (_BASE_DIR, _SRC_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import _common  # noqa: E402

MIGRATION_ID = "002_multiuser_composite_keys"
BACKUP_KEEP = 5

DEFAULT_DB_PATH = Path(_common.BASE_DIR) / "data" / "chess.db"


def _log(msg: str) -> None:
    print(f"[migrate_keys] {msg}", flush=True)


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone())


def _table_info(conn: sqlite3.Connection, table: str) -> list[tuple]:
    return conn.execute(f"PRAGMA table_info({table})").fetchall()


def _pk_cols(conn: sqlite3.Connection, table: str) -> list[str]:
    info = _table_info(conn, table)
    return [str(r[1]) for r in sorted(info, key=lambda x: x[5]) if int(r[5]) > 0]


def _cols(conn: sqlite3.Connection, table: str) -> set[str]:
    return {str(r[1]) for r in _table_info(conn, table)}


def _backup_db(db_path: Path, backup_dir: Path) -> Path | None:
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    dst = backup_dir / f"chess_pre_composite_keys_{stamp}.db"
    src = sqlite3.connect(str(db_path), timeout=30)
    try:
        src.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        out = sqlite3.connect(str(dst))
        try:
            src.backup(out)
            out.commit()
        finally:
            out.close()
    finally:
        src.close()
    files = sorted(backup_dir.glob("chess_pre_composite_keys_*.db"),
                   key=lambda p: p.stat().st_mtime, reverse=True)
    for old in files[BACKUP_KEEP:]:
        try:
            old.unlink()
        except OSError:
            pass
    return dst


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
    row = conn.execute("SELECT 1 FROM schema_migrations WHERE id=?", (migration_id,)).fetchone()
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


def _col_ddl(r: tuple, force_notnull_names: set[str] | None = None) -> str:
    name, ctype, notnull, dflt = str(r[1]), str(r[2] or ""), int(r[3] or 0), r[4]
    force_nn = force_notnull_names or set()
    if name in force_nn:
        null_clause = " NOT NULL"
    else:
        null_clause = " NOT NULL" if notnull else ""
    dflt_clause = f" DEFAULT {dflt}" if dflt is not None else ""
    return f'"{name}" {ctype}{null_clause}{dflt_clause}'


def _rebuild_games(conn: sqlite3.Connection) -> bool:
    if not _table_exists(conn, "games"):
        return False
    if _pk_cols(conn, "games") == ["user_id", "url"]:
        return False

    info = _table_info(conn, "games")
    cols_ddl = []
    for r in info:
        if str(r[1]) == "url":
            cols_ddl.append(f'"url" {str(r[2] or "TEXT")} NOT NULL')
        else:
            cols_ddl.append(_col_ddl(r))
    cols_ddl.append("PRIMARY KEY (user_id, url)")

    col_names = ", ".join(f'"{str(r[1])}"' for r in info)
    conn.execute(f"CREATE TABLE games_new ({', '.join(cols_ddl)})")
    conn.execute(f"INSERT INTO games_new ({col_names}) SELECT {col_names} FROM games")
    conn.execute("DROP TABLE games")
    conn.execute("ALTER TABLE games_new RENAME TO games")

    indexes = [
        ("idx_games_end_time", "games(end_time)"),
        ("idx_games_opening", "games(opening)"),
        ("idx_games_opp", "games(opp_username)"),
        ("idx_games_true_berserk", "games(is_true_berserk)"),
        ("idx_games_eco", "games(substr(eco, 1, 3))"),
        ("idx_games_dashboard", "games(end_time, my_rating, opp_rating)"),
        ("idx_games_user_time_end", "games(user_id, time_class, end_time)"),
        ("idx_games_user_url", "games(user_id, url)"),
    ]
    for idx_name, cols_sql in indexes:
        conn.execute(f"CREATE INDEX IF NOT EXISTS {idx_name} ON {cols_sql}")
    return True


def _rebuild_blunders(conn: sqlite3.Connection) -> bool:
    if not _table_exists(conn, "blunders"):
        return False

    info = _table_info(conn, "blunders")
    col_names_set = {str(r[1]) for r in info}
    if "user_id" not in col_names_set:
        _log("blunders: колонка user_id отсутствует — пересборка пропущена (сначала 03a)")
        return False

    fks = conn.execute("PRAGMA foreign_key_list(blunders)").fetchall()
    has_old_fk = any(
        str(f[2]) == "games" and str(f[3]) == "game_url" and str(f[4]) == "url"
        for f in fks
    )
    has_composite_fk = any(
        str(f[2]) == "games" and str(f[3]) == "user_id" and str(f[4]) == "user_id"
        for f in fks
    ) and any(
        str(f[2]) == "games" and str(f[3]) == "game_url" and str(f[4]) == "url"
        for f in fks
    )
    if has_composite_fk and not has_old_fk:
        return False

    cols_ddl = []
    for r in info:
        name = str(r[1])
        if name == "id":
            cols_ddl.append('"id" INTEGER PRIMARY KEY AUTOINCREMENT')
        elif name == "user_id":
            cols_ddl.append('"user_id" INTEGER NOT NULL DEFAULT 1')
        else:
            cols_ddl.append(_col_ddl(r))
    cols_ddl.append(
        "FOREIGN KEY (user_id, game_url) REFERENCES games(user_id, url) ON DELETE CASCADE"
    )

    col_names = ", ".join(f'"{str(r[1])}"' for r in info)
    conn.execute(f"CREATE TABLE blunders_new ({', '.join(cols_ddl)})")
    conn.execute(f"INSERT INTO blunders_new ({col_names}) SELECT {col_names} FROM blunders")
    conn.execute("DROP TABLE blunders")
    conn.execute("ALTER TABLE blunders_new RENAME TO blunders")

    indexes = [
        ("idx_blunders_game", "blunders(game_url)"),
        ("idx_blunders_move", "blunders(move_num)"),
        ("idx_blunders_mine", "blunders(is_my_blunder)"),
        ("idx_blunders_loss_cp", "blunders(loss_cp)"),
        ("idx_blunders_user_game", "blunders(user_id, game_url)"),
    ]
    for idx_name, cols_sql in indexes:
        conn.execute(f"CREATE INDEX IF NOT EXISTS {idx_name} ON {cols_sql}")
    return True


def _rebuild_checkins(conn: sqlite3.Connection) -> bool:
    if not _table_exists(conn, "checkins"):
        return False
    if _pk_cols(conn, "checkins") == ["user_id", "date"]:
        return False
    if "user_id" not in _cols(conn, "checkins"):
        _log("checkins: колонка user_id отсутствует — пересборка пропущена (сначала 03a)")
        return False

    info = _table_info(conn, "checkins")
    cols_ddl = []
    for r in info:
        name = str(r[1])
        if name == "id":
            continue
        if name == "date":
            cols_ddl.append(f'"date" {str(r[2] or "TEXT")} NOT NULL')
        elif name == "user_id":
            cols_ddl.append('"user_id" INTEGER NOT NULL DEFAULT 1')
        else:
            cols_ddl.append(_col_ddl(r))
    cols_ddl.append("PRIMARY KEY (user_id, date)")

    col_names = ", ".join(f'"{str(r[1])}"' for r in info if str(r[1]) != "id")
    conn.execute(f"CREATE TABLE checkins_new ({', '.join(cols_ddl)})")
    conn.execute(f"INSERT INTO checkins_new ({col_names}) SELECT {col_names} FROM checkins")
    conn.execute("DROP TABLE checkins")
    conn.execute("ALTER TABLE checkins_new RENAME TO checkins")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_checkins_date ON checkins(date)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_checkins_user_date ON checkins(user_id, date)")
    return True


def _rebuild_trainer_progress(conn: sqlite3.Connection) -> bool:
    if not _table_exists(conn, "trainer_progress"):
        return False
    if "user_id" not in _cols(conn, "trainer_progress"):
        _log("trainer_progress: колонка user_id отсутствует — пересборка пропущена (сначала 03a)")
        return False

    idx_list = conn.execute("PRAGMA index_list(trainer_progress)").fetchall()
    has_old_unique = False
    for idx in idx_list:
        idx_name = str(idx[1])
        is_unique = int(idx[2] or 0)
        if not is_unique:
            continue
        idx_cols = [str(r[2]) for r in conn.execute(f"PRAGMA index_info('{idx_name}')").fetchall()]
        if idx_cols == ["task_hash"]:
            has_old_unique = True
            break
    if not has_old_unique:
        return False

    info = _table_info(conn, "trainer_progress")
    cols_ddl = []
    for r in info:
        name = str(r[1])
        if name == "id":
            cols_ddl.append('"id" INTEGER PRIMARY KEY AUTOINCREMENT')
        elif name == "user_id":
            cols_ddl.append('"user_id" INTEGER NOT NULL DEFAULT 1')
        elif name == "task_hash":
            cols_ddl.append(f'"task_hash" {str(r[2] or "TEXT")} NOT NULL')
        else:
            cols_ddl.append(_col_ddl(r))
    cols_ddl.append("UNIQUE (user_id, task_hash)")

    col_names = ", ".join(f'"{str(r[1])}"' for r in info)
    conn.execute(f"CREATE TABLE trainer_progress_new ({', '.join(cols_ddl)})")
    conn.execute(f"INSERT INTO trainer_progress_new ({col_names}) SELECT {col_names} FROM trainer_progress")
    conn.execute("DROP TABLE trainer_progress")
    conn.execute("ALTER TABLE trainer_progress_new RENAME TO trainer_progress")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_trainer_next_review ON trainer_progress(next_review)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_trainer_user_hash ON trainer_progress(user_id, task_hash)")
    return True


def _rebuild_ui_snapshots(conn: sqlite3.Connection) -> bool:
    if not _table_exists(conn, "ui_snapshots"):
        return False
    info = _table_info(conn, "ui_snapshots")
    names = {str(r[1]) for r in info}
    if "snapshot_key" not in names and "key" not in names:
        return False
    pk = _pk_cols(conn, "ui_snapshots")
    if pk == ["user_id", "snapshot_key"] or pk == ["user_id", "key"]:
        return False
    if "user_id" not in names:
        _log("ui_snapshots: колонка user_id отсутствует — пересборка пропущена (сначала 03a)")
        return False

    key_col = "snapshot_key" if "snapshot_key" in names else "key"
    cols_ddl = []
    for r in info:
        name = str(r[1])
        if name == "user_id":
            cols_ddl.append('"user_id" INTEGER NOT NULL DEFAULT 1')
        elif name == key_col:
            cols_ddl.append(f'"{name}" {str(r[2] or "TEXT")} NOT NULL')
        else:
            cols_ddl.append(_col_ddl(r))
    cols_ddl.append(f"PRIMARY KEY (user_id, {key_col})")

    col_names = ", ".join(f'"{str(r[1])}"' for r in info)
    conn.execute(f"CREATE TABLE ui_snapshots_new ({', '.join(cols_ddl)})")
    conn.execute(f"INSERT INTO ui_snapshots_new ({col_names}) SELECT {col_names} FROM ui_snapshots")
    conn.execute("DROP TABLE ui_snapshots")
    conn.execute("ALTER TABLE ui_snapshots_new RENAME TO ui_snapshots")
    return True


def _ensure_sparring_user_id(conn: sqlite3.Connection) -> bool:
    if not _table_exists(conn, "sparring_games"):
        return False
    cols = _cols(conn, "sparring_games")
    if "user_id" in cols:
        return False
    conn.execute("ALTER TABLE sparring_games ADD COLUMN user_id INTEGER NOT NULL DEFAULT 1")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sparring_user_time ON sparring_games(user_id, played_at)")
    return True


def migrate(
    db_path: Path,
    dry_run: bool = False,
    no_backup: bool = False,
) -> dict[str, Any]:
    if not db_path.exists():
        raise FileNotFoundError(f"Файл базы не найден: {db_path}")

    backup_path: Path | None = None
    if not dry_run and not no_backup:
        backup_path = _backup_db(db_path, db_path.parent / "backup")
        _log(f"backup: {backup_path}")

    conn = sqlite3.connect(str(db_path), timeout=30)
    conn.row_factory = sqlite3.Row
    actions: list[str] = []
    try:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("BEGIN IMMEDIATE")

        _ensure_schema_migrations(conn)
        already = _is_applied(conn, MIGRATION_ID)
        _log(f"already_applied={already}")

        if _rebuild_games(conn):
            actions.append("games: PK -> (user_id, url)")
        if _rebuild_blunders(conn):
            actions.append("blunders: FK -> (user_id, game_url)")
        if _rebuild_checkins(conn):
            actions.append("checkins: PK -> (user_id, date)")
        if _rebuild_trainer_progress(conn):
            actions.append("trainer_progress: UNIQUE -> (user_id, task_hash)")
        if _rebuild_ui_snapshots(conn):
            actions.append("ui_snapshots: PK -> (user_id, snapshot_key)")
        if _ensure_sparring_user_id(conn):
            actions.append("sparring_games: +user_id")

        if dry_run:
            conn.rollback()
            _log("dry-run: rollback (изменения не сохранены)")
            backup_path = None
        else:
            _mark_applied(conn, MIGRATION_ID, f"actions={actions}")
            conn.commit()
            try:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.Error:
                pass
            _log(f"commit: ok, actions={actions}")

        return {
            "ok": True,
            "dry_run": dry_run,
            "db": str(db_path),
            "backup": str(backup_path) if backup_path else None,
            "actions": actions,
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
        try:
            conn.execute("PRAGMA foreign_keys = ON")
        except sqlite3.Error:
            pass
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Идемпотентная миграция составных ключей (games/blunders/checkins/trainer_progress/ui_snapshots)"
    )
    parser.add_argument("--db", default=str(DEFAULT_DB_PATH), help="Путь к chess.db")
    parser.add_argument("--dry-run", action="store_true", help="Показать без сохранения")
    parser.add_argument("--no-backup", action="store_true", help="Не делать бэкап")
    args = parser.parse_args(argv)
    try:
        res = migrate(Path(args.db), dry_run=args.dry_run, no_backup=args.no_backup)
        _log(f"result: {res}")
        return 0
    except Exception as exc:
        _log(f"FAILED: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
