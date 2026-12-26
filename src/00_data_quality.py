# File: src/00_data_quality.py
# Repo: Ayrat1986/Analyze
# Version: v25.3
# Date: 2026-12-26
# Изменения v25.3:
#  - FK-проверка blunders→games теперь composite: (user_id, game_url) → (user_id, url).
#  - Дубликаты games и PGN считаются в разрезе user_id (если колонка есть).
#  - check_multiuser_schema проверяет миграцию 002_multiuser_composite_keys и PK games=(user_id,url).
#  - Остальное без изменений (v25.2).
# ============================================================
import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)
sys.path.insert(0, SRC_DIR)

import _common

DB_FILE = str(_common.BASE_DIR / "data" / "chess.db")
STOCKFISH_CACHE = str(_common.BASE_DIR / "data" / "stockfish_cache.json")
REPORTS_DIR = str(_common.REPORTS_DIR)

try:
    import colorama
    colorama.init()
    GREEN = "\033[92m"
    YELLOW = "\033[93m"
    RED = "\033[91m"
    CYAN = "\033[96m"
    RESET = "\033[0m"
except ImportError:
    GREEN = YELLOW = RED = CYAN = RESET = ""


class Checker:
    def __init__(self):
        self.passed = 0
        self.warnings = 0
        self.failed = 0
        self.messages = []

    def ok(self, msg: str):
        self.passed += 1
        self.messages.append(f"{GREEN}✅ OK{RESET}  {msg}")
        print(f"{GREEN}✅ OK{RESET}  {msg}")

    def warn(self, msg: str):
        self.warnings += 1
        self.messages.append(f"{YELLOW}⚠️  WARN{RESET} {msg}")
        print(f"{YELLOW}⚠️  WARN{RESET} {msg}")

    def fail(self, msg: str):
        self.failed += 1
        self.messages.append(f"{RED}❌ FAIL{RESET} {msg}")
        print(f"{RED}❌ FAIL{RESET} {msg}")

    def info(self, msg: str):
        self.messages.append(f"{CYAN}ℹ️  INFO{RESET} {msg}")
        print(f"{CYAN}ℹ️  INFO{RESET} {msg}")

    def summary(self) -> bool:
        print()
        print("=" * 60)
        print(" ИТОГ ПРОВЕРКИ")
        print("=" * 60)
        print(f"  {GREEN}Пройдено:{RESET}     {self.passed}")
        print(f"  {YELLOW}Предупреждений:{RESET} {self.warnings}")
        print(f"  {RED}Ошибок:{RESET}       {self.failed}")
        print()
        return self.failed == 0


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone())


def _table_cols(conn: sqlite3.Connection, table: str) -> set[str]:
    if not _table_exists(conn, table):
        return set()
    return {str(r[1]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def check_db_exists(chk: Checker) -> bool:
    if not os.path.exists(DB_FILE):
        chk.fail(f"БД не найдена: {DB_FILE}")
        return False
    size_mb = os.path.getsize(DB_FILE) / (1024 * 1024)
    chk.ok(f"БД найдена: {size_mb:.1f} МБ")
    return True


def check_integrity(chk: Checker, conn: sqlite3.Connection):
    cur = conn.cursor()
    cur.execute("PRAGMA integrity_check")
    result = cur.fetchone()[0]
    if result == "ok":
        chk.ok("PRAGMA integrity_check: ok (файл БД цел)")
    else:
        chk.fail(f"PRAGMA integrity_check: {result} (БД битая!)")

    cur.execute("PRAGMA foreign_key_check")
    violations = cur.fetchall()
    if not violations:
        chk.ok("PRAGMA foreign_key_check: 0 нарушений (FK работают)")
    else:
        chk.warn(f"PRAGMA foreign_key_check: {len(violations)} нарушений")
        for v in violations[:3]:
            chk.warn(f"  {v}")


def check_fk_integrity(chk: Checker, conn: sqlite3.Connection):
    if not _table_exists(conn, "blunders") or not _table_exists(conn, "games"):
        chk.warn("FK целостность: таблицы games/blunders отсутствуют")
        return

    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM blunders")
    total_blunders = cur.fetchone()[0]

    b_cols = _table_cols(conn, "blunders")
    g_cols = _table_cols(conn, "games")

    if "user_id" in b_cols and "user_id" in g_cols:
        cur.execute("""
            SELECT COUNT(*) FROM blunders b
            WHERE NOT EXISTS (
                SELECT 1 FROM games g
                WHERE g.user_id = b.user_id AND g.url = b.game_url
            )
        """)
    else:
        cur.execute("""
            SELECT COUNT(*) FROM blunders b
            WHERE NOT EXISTS (SELECT 1 FROM games g WHERE g.url = b.game_url)
        """)
    orphans = cur.fetchone()[0]

    if orphans == 0:
        chk.ok(f"FK целостность: {total_blunders} зевков, 0 orphans")
    else:
        chk.fail(f"FK нарушена: {orphans} зевков ссылаются на несуществующие игры")


def check_duplicates(chk: Checker, conn: sqlite3.Connection):
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM games")
    n_games = cur.fetchone()[0]

    g_cols = _table_cols(conn, "games")
    if "user_id" in g_cols:
        cur.execute("""
            SELECT COUNT(*) FROM (
                SELECT user_id, url, COUNT(*) as cnt
                FROM games GROUP BY user_id, url HAVING cnt > 1
            )
        """)
    else:
        cur.execute("""
            SELECT COUNT(*) FROM (
                SELECT url, COUNT(*) as cnt
                FROM games GROUP BY url HAVING cnt > 1
            )
        """)
    dups = cur.fetchone()[0]

    if dups == 0:
        chk.ok(f"Уникальность games: {n_games} партий, 0 дубликатов")
    else:
        chk.fail(f"Найдено {dups} дубликатов (user_id, url) в games")


def check_duplicate_pgn(chk: Checker, conn: sqlite3.Connection):
    cur = conn.cursor()
    g_cols = _table_cols(conn, "games")
    if "user_id" in g_cols:
        cur.execute("""
            SELECT COUNT(*) FROM (
                SELECT user_id, pgn, COUNT(*) as cnt
                FROM games
                WHERE pgn IS NOT NULL AND pgn != ''
                GROUP BY user_id, pgn HAVING cnt > 1
            )
        """)
    else:
        cur.execute("""
            SELECT COUNT(*) FROM (
                SELECT pgn, COUNT(*) as cnt
                FROM games
                WHERE pgn IS NOT NULL AND pgn != ''
                GROUP BY pgn HAVING cnt > 1
            )
        """)
    dups = cur.fetchone()[0]
    if dups == 0:
        chk.ok("Дубликаты PGN: 0 (все партии уникальны)")
    else:
        chk.warn(f"Дубликаты PGN: {dups} (одна партия сыграна дважды)")


def check_next_move_time(chk: Checker, conn: sqlite3.Connection):
    if not _table_exists(conn, "blunders"):
        return
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM blunders WHERE is_my_blunder = 1")
    total = cur.fetchone()[0]

    cur.execute("""
        SELECT COUNT(*) FROM blunders
        WHERE is_my_blunder = 1 AND next_move_time IS NOT NULL
    """)
    filled = cur.fetchone()[0]

    if total == 0:
        chk.warn("next_move_time: нет зевков для проверки")
        return

    pct = filled / total * 100
    if pct >= 90:
        chk.ok(f"next_move_time: {filled}/{total} ({pct:.1f}%) заполнено")
    elif pct >= 50:
        chk.warn(f"next_move_time: {filled}/{total} ({pct:.1f}%) — меньше 90%")
    else:
        chk.fail(f"next_move_time: только {filled}/{total} ({pct:.1f}%) — Tilt Timer сломан")


def check_acpl_sanity(chk: Checker, conn: sqlite3.Connection):
    cur = conn.cursor()
    cur.execute("PRAGMA table_info(games)")
    game_cols = {row[1] for row in cur.fetchall()}
    len_filter = ""
    for candidate_col in ("plies", "total_moves", "game_length", "moves_normal", "moves"):
        if candidate_col in game_cols:
            min_val = 20 if candidate_col == "plies" else 10
            len_filter = f" AND COALESCE({candidate_col}, 0) >= {min_val}"
            break
    if not len_filter and "pgn" in game_cols:
        len_filter = " AND LENGTH(COALESCE(pgn, '')) > 150"

    cur.execute(
        f"""
        SELECT
            COUNT(*) FILTER (WHERE acpl > 0),
            MIN(CASE WHEN acpl > 0 THEN acpl END),
            MAX(CASE WHEN acpl > 0 THEN acpl END),
            AVG(CASE WHEN acpl > 0 THEN acpl END)
        FROM games
        WHERE is_lag=0 AND is_cheater=0{len_filter}
        """
    )
    n, mn, mx, avg = cur.fetchone()

    if not n:
        chk.warn("ACPL: нет партий с acpl > 0")
        return

    issues = []
    if mn < 5:
        issues.append(f"min={mn:.1f} (слишком мало)")
    if mx > 300:
        issues.append(f"max={mx:.1f} (выброс >300 CP, старые партии с матами)")
    if avg < 20 or avg > 150:
        issues.append(f"avg={avg:.1f} (вне нормы 20-150)")

    if issues:
        chk.warn(f"ACPL sanity: {'; '.join(issues)}")
    else:
        chk.ok(f"ACPL: n={n}, min={mn:.1f}, avg={avg:.1f}, max={mx:.1f}")


def check_opening_line(chk: Checker, conn: sqlite3.Connection):
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM games WHERE is_lag=0 AND is_cheater=0")
    total = cur.fetchone()[0] or 1

    cur.execute("""
        SELECT COUNT(*) FROM games
        WHERE is_lag=0 AND is_cheater=0
          AND opening_line IS NOT NULL AND opening_line != ''
    """)
    filled = cur.fetchone()[0]
    pct = filled / total * 100

    if pct >= 95:
        chk.ok(f"opening_line: {filled}/{total} ({pct:.1f}%) заполнено")
    elif pct >= 50:
        chk.warn(f"opening_line: {filled}/{total} ({pct:.1f}%) — меньше 95%.")
    else:
        chk.fail(f"opening_line: только {filled}/{total} ({pct:.1f}%)")


def check_stockfish_cache(chk: Checker):
    if not os.path.exists(STOCKFISH_CACHE):
        chk.warn("stockfish_cache.json не найден")
        return

    size_mb = os.path.getsize(STOCKFISH_CACHE) / (1024 * 1024)
    try:
        with open(STOCKFISH_CACHE, "r", encoding="utf-8") as f:
            cache = json.load(f)
        if not isinstance(cache, dict):
            chk.fail("stockfish_cache: не dict")
            return
        n = len([k for k in cache if not str(k).startswith("_")])
        sample_key = next((k for k in cache if not str(k).startswith("_")), None)
        if sample_key is None:
            chk.warn(f"stockfish_cache: {n} партий, но нет ни одной записи (только _meta)")
            return
        sample = cache[sample_key]
        required = ("acpl", "blunders", "pgn")
        missing = [r for r in required if r not in sample]
        if missing:
            chk.warn(f"stockfish_cache: {n} партий, но у sample нет {missing}")
        else:
            chk.ok(f"stockfish_cache: {n} партий ({size_mb:.1f} МБ)")
    except json.JSONDecodeError as e:
        chk.fail(f"stockfish_cache: битый JSON — {e}")


def check_multiuser_schema(chk: Checker, conn: sqlite3.Connection):
    """Проверки мультипользовательской схемы (users, user_id, time_class, monitoring PK)."""
    if not _table_exists(conn, "users"):
        chk.warn("multiuser: таблица users отсутствует (запусти 03a_migrate_multiuser.py)")
        return

    cur = conn.cursor()
    cur.execute("SELECT id, provider, username FROM users WHERE provider='local' AND id=1")
    owner = cur.fetchone()
    if owner:
        chk.ok(f"multiuser: users есть, владелец id=1 (provider=local, username={owner[2]!r})")
    else:
        chk.fail("multiuser: users есть, но нет владельца id=1 provider='local'")

    if _table_exists(conn, "schema_migrations"):
        for mig in ("001_multiuser_time_class", "002_multiuser_composite_keys"):
            row = conn.execute(
                "SELECT 1 FROM schema_migrations WHERE id=?", (mig,)
            ).fetchone()
            if row:
                chk.ok(f"multiuser: миграция {mig} применена")
            else:
                chk.warn(f"multiuser: миграция {mig} не отмечена в schema_migrations")
    else:
        chk.warn("multiuser: таблица schema_migrations отсутствует")

    g_cols = _table_cols(conn, "games")
    has_uid = "user_id" in g_cols
    has_tc = "time_class" in g_cols
    if has_uid and has_tc:
        chk.ok("multiuser: games.user_id и games.time_class присутствуют")
    else:
        missing = [c for c in ("user_id", "time_class") if c not in g_cols]
        chk.fail(f"multiuser: в games отсутствуют колонки {missing}")

    if _table_exists(conn, "games"):
        info = conn.execute("PRAGMA table_info(games)").fetchall()
        pk_cols = [str(r[1]) for r in sorted(info, key=lambda x: x[5]) if int(r[5]) > 0]
        if pk_cols == ["user_id", "url"]:
            chk.ok("multiuser: games PK = (user_id, url)")
        else:
            chk.warn(f"multiuser: games PK = {pk_cols} (ожидается (user_id, url))")

    if has_uid:
        bad_uid = conn.execute(
            "SELECT COUNT(*) FROM games WHERE user_id IS NULL OR user_id <= 0"
        ).fetchone()[0] or 0
        if bad_uid == 0:
            chk.ok("multiuser: games.user_id заполнен у всех партий")
        else:
            chk.warn(f"multiuser: games с пустым/некорректным user_id: {bad_uid}")

    if has_tc:
        bad_tc = conn.execute(
            "SELECT COUNT(*) FROM games WHERE time_class IS NULL OR time_class = ''"
        ).fetchone()[0] or 0
        if bad_tc == 0:
            chk.ok("multiuser: games.time_class заполнен у всех партий")
        else:
            chk.warn(f"multiuser: games с пустым time_class: {bad_tc}")

    if _table_exists(conn, "monitoring_log"):
        info = conn.execute("PRAGMA table_info(monitoring_log)").fetchall()
        pk_cols = [str(r[1]) for r in sorted(info, key=lambda x: x[5]) if int(r[5]) > 0]
        if pk_cols == ["user_id", "date"]:
            chk.ok("multiuser: monitoring_log PK = (user_id, date)")
        else:
            chk.warn(f"multiuser: monitoring_log PK = {pk_cols} (ожидается (user_id, date))")


def check_scope_breakdown(chk: Checker, conn: sqlite3.Connection, user_id: int = 0, time_class: str = "all"):
    """Информационное распределение партий по user_id / time_class."""
    if not _table_exists(conn, "games"):
        return
    g_cols = _table_cols(conn, "games")
    if "user_id" not in g_cols or "time_class" not in g_cols:
        return

    where = []
    params: list = []
    if int(user_id) > 0:
        where.append("user_id = ?")
        params.append(int(user_id))
    tc = str(time_class or "all").strip().lower()
    if tc and tc != "all":
        where.append("time_class = ?")
        params.append(tc)
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""

    rows = conn.execute(
        f"SELECT user_id, time_class, COUNT(*) FROM games{where_sql} "
        f"GROUP BY user_id, time_class ORDER BY user_id, time_class",
        params,
    ).fetchall()
    if not rows:
        chk.info("scope: нет партий для breakdown")
        return

    total = sum(r[2] for r in rows)
    parts = [f"u{r[0]}/{r[1]}={r[2]}" for r in rows]
    chk.info(f"scope: всего {total} партий (" + ", ".join(parts) + ")")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--user-id", type=int, default=0, help="0 = все пользователи (только для info/breakdown)")
    parser.add_argument("--time-class", type=str, default="all", help="bullet/blitz/rapid/all")
    args = parser.parse_args()

    print("=" * 60)
    print(" 00_data_quality.py — Кросс-проверки целостности (v25.3)")
    print("=" * 60)
    print()

    chk = Checker()

    if not check_db_exists(chk):
        chk.summary()
        return 1

    conn = sqlite3.connect(DB_FILE)
    try:
        check_integrity(chk, conn)
        check_fk_integrity(chk, conn)
        check_duplicates(chk, conn)
        check_duplicate_pgn(chk, conn)
        check_next_move_time(chk, conn)
        check_acpl_sanity(chk, conn)
        check_opening_line(chk, conn)
        check_multiuser_schema(chk, conn)
        check_scope_breakdown(chk, conn, user_id=args.user_id, time_class=args.time_class)
    finally:
        conn.close()

    check_stockfish_cache(chk)

    ok = chk.summary()

    report_path = os.path.join(REPORTS_DIR, "data_quality.txt")
    os.makedirs(REPORTS_DIR, exist_ok=True)
    with open(report_path, "w", encoding="utf-8") as f:
        f.write("=" * 60 + "\n")
        f.write(" DATA QUALITY REPORT (v25.3)\n")
        f.write("=" * 60 + "\n\n")
        for m in chk.messages:
            clean = m
            for c in (GREEN, YELLOW, RED, CYAN, RESET):
                clean = clean.replace(c, "")
            f.write(clean + "\n")
        f.write(f"\nИтог: passed={chk.passed}, warnings={chk.warnings}, failed={chk.failed}\n")
    print(f"\n📄 Отчёт: {report_path}")

    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())