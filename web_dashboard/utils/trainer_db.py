# File: web_dashboard/utils/trainer_db.py
# Repo: Ayrat1986/Analyze
# Version: v2.0
# Date: 2026-12-26
# Изменения v2.0:
#  - Мультипользовательский trainer_progress: PK (user_id, task_hash).
#  - Все операции scoped по user_id = utils.db.get_active_user_id().
#  - ensure_table(): CREATE TABLE IF NOT EXISTS (новая схема) + ALTER для старых БД.
#  - Поддержка legacy-схемы (UNIQUE task_hash) через флаг _trainer_legacy_schema:
#    mark_* использует ON CONFLICT(task_hash), прогресс будет общим с владельцем
#    до пересборки таблицы (после sync_now).
#  - mark_*: SELECT + UPDATE/INSERT (универсально для старой и новой PK).
# ============================================================
import hashlib
import time
import streamlit as st

try:
    from utils.db import get_connection, get_active_user_id
except ModuleNotFoundError:
    from web_dashboard.utils.db import get_connection, get_active_user_id


def _execute(query: str, params=()) -> bool:
    for attempt in range(5):
        try:
            conn = get_connection()
            cur = conn.cursor()
            cur.execute(query, params)
            conn.commit()
            return True
        except Exception as e:
            if "locked" in str(e).lower():
                time.sleep(0.5 * (attempt + 1))
                continue
            break
    return False


def _fetchall(query: str, params=()) -> list:
    try:
        conn = get_connection()
        cur = conn.cursor()
        cur.execute(query, params)
        if cur.description is None:
            return []
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]
    except Exception:
        return []


def _fetchone(query: str, params=()):
    rows = _fetchall(query, params)
    return rows[0] if rows else None


def _get_uid() -> int:
    try:
        return int(get_active_user_id())
    except Exception:
        return 1


def _detect_legacy_schema() -> bool:
    """
    True, если в trainer_progress есть UNIQUE-индекс только по task_hash (без user_id).
    Такая схема была до 03b. В этом случае PK = (user_id, task_hash) ещё не введён,
    и ON CONFLICT(user_id, task_hash) не сработает.
    """
    try:
        conn = get_connection()
        cur = conn.cursor()
        cur.execute("PRAGMA index_list(trainer_progress)")
        indexes = cur.fetchall()
        for idx in indexes:
            idx_name = idx[1]
            is_unique = int(idx[2]) if len(idx) > 2 else 0
            if not is_unique:
                continue
            cur.execute(f"PRAGMA index_info('{idx_name}')")
            cols = [r[2] for r in cur.fetchall()]
            if cols == ["task_hash"]:
                return True
            if cols == ["user_id", "task_hash"]:
                return False
    except Exception:
        pass
    return False


def ensure_table():
    if st.session_state.get("_trainer_table_ready"):
        return

    # Новая схема (совпадает с 03b): PK (user_id, task_hash).
    _execute("""
        CREATE TABLE IF NOT EXISTS trainer_progress (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL DEFAULT 1,
            task_hash TEXT NOT NULL,
            task_type TEXT NOT NULL,
            fen TEXT NOT NULL,
            status TEXT NOT NULL,
            attempts INTEGER DEFAULT 1,
            last_seen INTEGER,
            next_review INTEGER,
            created_at INTEGER NOT NULL,
            UNIQUE (user_id, task_hash)
        )
    """)

    # Старая БД (до 03b): нет колонки user_id — добавим её через ALTER.
    cols = {r["name"] for r in _fetchall("PRAGMA table_info(trainer_progress)")}
    if "user_id" not in cols:
        _execute("ALTER TABLE trainer_progress ADD COLUMN user_id INTEGER NOT NULL DEFAULT 1")

    legacy = _detect_legacy_schema()
    st.session_state["_trainer_legacy_schema"] = legacy
    st.session_state["_trainer_table_ready"] = True


def task_hash(task_type: str, fen: str) -> str:
    return hashlib.sha256(f"{task_type}:{fen}".encode("utf-8")).hexdigest()[:16]


def _update_session(task_type, fen, status):
    if "trainer_session" not in st.session_state:
        st.session_state["trainer_session"] = {}
    h = task_hash(task_type, fen)
    st.session_state["trainer_session"][h] = {
        "status": status,
        "fen": fen,
        "task_type": task_type,
        "ts": time.time(),
        "user_id": _get_uid(),
    }


def _upsert_progress(
    task_type: str,
    fen: str,
    status: str,
    next_review,
):
    """
    Универсальный апсерт:
      - новая схема (PK user_id, task_hash) — фильтр по обоим;
      - legacy (UNIQUE task_hash) — фильтр по task_hash.
    """
    ensure_table()
    uid = _get_uid()
    legacy = bool(st.session_state.get("_trainer_legacy_schema"))
    h = task_hash(task_type, fen)
    now = int(time.time())

    if legacy:
        existing = _fetchone(
            "SELECT id, attempts FROM trainer_progress WHERE task_hash = ?",
            (h,),
        )
    else:
        existing = _fetchone(
            "SELECT id, attempts FROM trainer_progress WHERE user_id = ? AND task_hash = ?",
            (uid, h),
        )

    if existing:
        if legacy:
            _execute(
                """
                UPDATE trainer_progress
                SET status = ?, attempts = attempts + 1,
                    last_seen = ?, next_review = ?
                WHERE task_hash = ?
                """,
                (status, now, next_review, h),
            )
        else:
            _execute(
                """
                UPDATE trainer_progress
                SET status = ?, attempts = attempts + 1,
                    last_seen = ?, next_review = ?
                WHERE user_id = ? AND task_hash = ?
                """,
                (status, now, next_review, uid, h),
            )
        return

    # INSERT
    if legacy:
        ok = _execute(
            """
            INSERT INTO trainer_progress
                (user_id, task_hash, task_type, fen, status, attempts,
                 last_seen, next_review, created_at)
            VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?)
            """,
            (uid, h, task_type, fen, status, now, next_review, now),
        )
        if not ok:
            # Упало на UNIQUE(task_hash) — значит параллельный insert другого пользователя;
            # трактуем как update по hash.
            _execute(
                """
                UPDATE trainer_progress
                SET status = ?, attempts = attempts + 1,
                    last_seen = ?, next_review = ?
                WHERE task_hash = ?
                """,
                (status, now, next_review, h),
            )
    else:
        _execute(
            """
            INSERT INTO trainer_progress
                (user_id, task_hash, task_type, fen, status, attempts,
                 last_seen, next_review, created_at)
            VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?)
            """,
            (uid, h, task_type, fen, status, now, next_review, now),
        )


def mark_solved(task_type: str, fen: str):
    _update_session(task_type, fen, "solved")
    _upsert_progress(task_type, fen, "solved", None)


def mark_failed(task_type: str, fen: str, retry_days: int = 3):
    _update_session(task_type, fen, "failed")
    next_review = int(time.time()) + retry_days * 86400
    _upsert_progress(task_type, fen, "failed", next_review)


def mark_skipped(task_type: str, fen: str):
    _update_session(task_type, fen, "skipped")
    next_review = int(time.time()) + 86400
    _upsert_progress(task_type, fen, "skipped", next_review)


def get_status(task_type: str, fen: str) -> dict:
    ensure_table()
    uid = _get_uid()
    legacy = bool(st.session_state.get("_trainer_legacy_schema"))
    h = task_hash(task_type, fen)

    if "trainer_session" in st.session_state and h in st.session_state["trainer_session"]:
        sess_data = st.session_state["trainer_session"][h]
        return {
            "status": sess_data["status"],
            "attempts": 1,
            "last_seen": sess_data["ts"],
            "next_review": None,
        }

    if legacy:
        row = _fetchone(
            "SELECT status, attempts, last_seen, next_review FROM trainer_progress WHERE task_hash = ?",
            (h,),
        )
    else:
        row = _fetchone(
            """
            SELECT status, attempts, last_seen, next_review
            FROM trainer_progress
            WHERE user_id = ? AND task_hash = ?
            """,
            (uid, h),
        )
    return row if row else None


def get_active_fens(task_type: str) -> set:
    ensure_table()
    uid = _get_uid()
    legacy = bool(st.session_state.get("_trainer_legacy_schema"))
    now = int(time.time())
    active = set()

    if legacy:
        rows = _fetchall(
            """
            SELECT fen FROM trainer_progress
            WHERE task_type = ?
              AND (status = 'solved' OR (next_review IS NOT NULL AND next_review > ?))
            """,
            (task_type, now),
        )
    else:
        rows = _fetchall(
            """
            SELECT fen FROM trainer_progress
            WHERE user_id = ? AND task_type = ?
              AND (status = 'solved' OR (next_review IS NOT NULL AND next_review > ?))
            """,
            (uid, task_type, now),
        )
    active.update({r["fen"] for r in rows})

    if "trainer_session" in st.session_state:
        for data in st.session_state["trainer_session"].values():
            if (
                data["task_type"] == task_type
                and data["status"] in ("solved", "skipped", "failed")
                and data.get("user_id") == uid
            ):
                active.add(data["fen"])

    return active


def get_stats() -> dict:
    ensure_table()
    uid = _get_uid()
    legacy = bool(st.session_state.get("_trainer_legacy_schema"))
    result = {
        "solved": {"n": 0, "attempts": 0},
        "failed": {"n": 0, "attempts": 0},
        "skipped": {"n": 0, "attempts": 0},
    }
    for status in ("solved", "failed", "skipped"):
        if legacy:
            row = _fetchone(
                "SELECT COUNT(*) as n, SUM(attempts) as att FROM trainer_progress WHERE status = ?",
                (status,),
            )
        else:
            row = _fetchone(
                "SELECT COUNT(*) as n, SUM(attempts) as att FROM trainer_progress WHERE user_id = ? AND status = ?",
                (uid, status),
            )
        if row:
            result[status]["n"] = row["n"] or 0
            result[status]["attempts"] = row["att"] or 0

    result["total"] = sum(v["n"] for v in result.values() if isinstance(v, dict))
    return result


def get_stats_by_type() -> dict:
    ensure_table()
    uid = _get_uid()
    legacy = bool(st.session_state.get("_trainer_legacy_schema"))
    result = {}

    if legacy:
        rows = _fetchall(
            "SELECT task_type, status, COUNT(*) as n FROM trainer_progress GROUP BY task_type, status"
        )
    else:
        rows = _fetchall(
            """
            SELECT task_type, status, COUNT(*) as n
            FROM trainer_progress
            WHERE user_id = ?
            GROUP BY task_type, status
            """,
            (uid,),
        )

    for r in rows:
        tt = r["task_type"]
        if tt not in result:
            result[tt] = {"solved": 0, "failed": 0, "skipped": 0}
        result[tt][r["status"]] = r["n"]
    return result


def get_archive(limit: int = 100) -> list:
    ensure_table()
    uid = _get_uid()
    legacy = bool(st.session_state.get("_trainer_legacy_schema"))

    if legacy:
        res = _fetchall(
            """
            SELECT task_type, fen, status, attempts, last_seen, created_at
            FROM trainer_progress
            WHERE status = 'solved'
            ORDER BY last_seen DESC LIMIT ?
            """,
            (limit,),
        )
    else:
        res = _fetchall(
            """
            SELECT task_type, fen, status, attempts, last_seen, created_at
            FROM trainer_progress
            WHERE user_id = ? AND status = 'solved'
            ORDER BY last_seen DESC LIMIT ?
            """,
            (uid, limit),
        )

    if "trainer_session" in st.session_state:
        for data in st.session_state["trainer_session"].values():
            if data["status"] == "solved" and data.get("user_id") == uid:
                if not any(r["fen"] == data["fen"] for r in res):
                    res.append({
                        "task_type": data["task_type"],
                        "fen": data["fen"],
                        "status": "solved",
                        "attempts": 1,
                        "last_seen": data["ts"],
                        "created_at": data["ts"],
                    })

    res.sort(key=lambda x: x["last_seen"], reverse=True)
    return res[:limit]


def reset_task(task_type: str, fen: str):
    ensure_table()
    uid = _get_uid()
    legacy = bool(st.session_state.get("_trainer_legacy_schema"))
    h = task_hash(task_type, fen)

    if legacy:
        _execute("DELETE FROM trainer_progress WHERE task_hash = ?", (h,))
    else:
        _execute(
            "DELETE FROM trainer_progress WHERE user_id = ? AND task_hash = ?",
            (uid, h),
        )

    if "trainer_session" in st.session_state and h in st.session_state["trainer_session"]:
        del st.session_state["trainer_session"][h]