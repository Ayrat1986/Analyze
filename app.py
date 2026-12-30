# app.py
# Version: v2.0 (2026-12-30)
# Изменения v2.0:
#  - Добавлен мультипользовательский профиль (src/user_profile.py).
#  - Методы get_user_profile / set_user_profile.
#  - Запуск workflow_dispatch через GitHub API (trigger_user_pipeline).
#  - Загрузка mobile_snapshot_<tc>.json (refresh_mobile_snapshot / get_mobile_snapshot).
#  - Локальный запуск run.py с --username/--provider/--time-class.
import atexit
import datetime as dt
import hashlib
import json
import math
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path
from threading import Lock, Thread
from typing import Any

import webview

try:
    import chess
except ImportError:
    chess = None


def get_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def get_bundle_dir() -> Path:
    meipass = getattr(sys, "_MEIPASS", None)
    return Path(meipass) if meipass else get_base_dir()


BASE_DIR = get_base_dir()
BUNDLE_DIR = get_bundle_dir()
DB_PATH = BASE_DIR / "data" / "chess.db"
CONFIG_PATH = BASE_DIR / "data" / "config.json"
UI_PATH = BUNDLE_DIR / "ui" / "index.html"
MY_USERNAME = "ayrat_1986"

if str(BASE_DIR / "src") not in sys.path:
    sys.path.insert(0, str(BASE_DIR / "src"))
import user_profile as _user_profile

WINDOW_DAYS_MAP: dict[str, int | None] = {
    "1d": 1,
    "7d": 7,
    "30d": 30,
    "90d": 90,
    "365d": None,
}


class PersistentStockfish:
    """Постоянный интерактивный UCI-процесс Stockfish без обрыва по EOF."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._exe_path: Path | None = None

    def _find_exe(self) -> Path | None:
        candidates = [
            BASE_DIR / "data" / "engine" / "stockfish.exe",
            BASE_DIR / "engine" / "stockfish.exe",
            BASE_DIR / "stockfish.exe",
        ]
        for p in candidates:
            if p.exists():
                return p
        for folder in [
            BASE_DIR / "data" / "engine",
            BASE_DIR / "engine",
            BASE_DIR / "data",
            BASE_DIR,
        ]:
            if folder.exists():
                matches = sorted(folder.glob("stockfish*.exe"))
                if matches:
                    return matches[0]
        which_sf = shutil.which("stockfish")
        return Path(which_sf) if which_sf else None

    def _read_until(self, prefix: str, timeout: float = 10.0) -> list[str]:
        if not self._proc or not self._proc.stdout:
            return []
        lines: list[str] = []
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            line = self._proc.stdout.readline()
            if not line:
                break
            s = line.strip()
            lines.append(s)
            if s.startswith(prefix):
                break
        return lines

    def _ensure_started(self) -> bool:
        if self._proc is not None and self._proc.poll() is None:
            return True
        self.close()
        exe = self._find_exe()
        if not exe:
            return False
        self._exe_path = exe
        self._proc = subprocess.Popen(
            [str(exe)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        assert self._proc.stdin is not None
        self._proc.stdin.write("uci\n")
        self._proc.stdin.flush()
        self._read_until("uciok", timeout=8.0)

        self._proc.stdin.write("setoption name Threads value 2\n")
        self._proc.stdin.write("setoption name Hash value 64\n")
        self._proc.stdin.write("isready\n")
        self._proc.stdin.flush()
        ready = self._read_until("readyok", timeout=8.0)
        return any(r.startswith("readyok") for r in ready)

    def evaluate(self, fen: str, depth: int = 16) -> dict[str, Any]:
        with self._lock:
            if not self._ensure_started() or not self._proc or not self._proc.stdin:
                return {
                    "ok": False,
                    "error": f"Файл stockfish*.exe не найден в {BASE_DIR / 'data' / 'engine'}.",
                }
            try:
                self._proc.stdin.write("isready\n")
                self._proc.stdin.flush()
                self._read_until("readyok", timeout=5.0)

                self._proc.stdin.write(f"position fen {fen}\n")
                self._proc.stdin.write(f"go depth {int(depth)}\n")
                self._proc.stdin.flush()

                lines = self._read_until("bestmove ", timeout=15.0)
                best_move: str | None = None
                stm_cp: int | None = None
                stm_mate: int | None = None
                pv_moves: list[str] = []

                for s in lines:
                    if s.startswith("info ") and " pv " in s:
                        tokens = s.split()
                        is_bound = "upperbound" in tokens or "lowerbound" in tokens
                        if "cp" in tokens and (not is_bound or stm_cp is None):
                            stm_cp = int(tokens[tokens.index("cp") + 1])
                            stm_mate = None
                        elif "mate" in tokens and (not is_bound or stm_mate is None):
                            stm_mate = int(tokens[tokens.index("mate") + 1])
                            stm_cp = None
                        pv_idx = tokens.index("pv")
                        pv_moves = tokens[pv_idx + 1 :]
                    elif s.startswith("bestmove "):
                        best_move = s.split()[1]

                if not best_move or best_move == "(none)":
                    return {"ok": False, "error": "В позиции нет легальных ходов."}

                return {
                    "ok": True,
                    "best_uci": best_move,
                    "stm_cp": stm_cp,
                    "stm_mate": stm_mate,
                    "pv": pv_moves or [best_move],
                }
            except Exception as exc:
                self.close()
                return {"ok": False, "error": str(exc)}

    def close(self) -> None:
        if self._proc is not None:
            try:
                if self._proc.stdin:
                    self._proc.stdin.write("quit\n")
                    self._proc.stdin.flush()
                self._proc.terminate()
            except Exception:
                pass
            self._proc = None


class DesktopAPI:
    def __init__(self) -> None:
        self._pipeline_lock = Lock()
        self._pipeline_running = False
        self._engine = PersistentStockfish()
        self._profile = _user_profile
        atexit.register(self._engine.close)

    def _my_username(self) -> str:
        try:
            u = self._profile.get_profile().get("username") or ""
            return u.strip() or MY_USERNAME
        except Exception:
            return MY_USERNAME

    def _connect(self) -> sqlite3.Connection:
        if not DB_PATH.exists():
            raise FileNotFoundError(f"База не найдена: {DB_PATH}")
        conn = sqlite3.connect(str(DB_PATH), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _table_cols(self, conn: sqlite3.Connection, table: str) -> list[str]:
        return [r[1] for r in conn.execute(f"PRAGMA table_info({table});").fetchall()]

    def _ensure_trainer_progress_table(self, conn: sqlite3.Connection) -> set[str]:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS trainer_progress (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_hash TEXT,
                task_type TEXT DEFAULT 'blunder_deck',
                fen TEXT NOT NULL,
                status TEXT NOT NULL,
                mode TEXT DEFAULT 'B',
                user_uci TEXT,
                elapsed_ms INTEGER,
                attempts INTEGER DEFAULT 1,
                last_seen INTEGER,
                next_review INTEGER,
                created_at INTEGER
            )
            """
        )
        existing = {r[1] for r in conn.execute("PRAGMA table_info(trainer_progress);").fetchall()}
        needed_cols = {
            "task_hash": "TEXT",
            "task_type": "TEXT DEFAULT 'blunder_deck'",
            "fen": "TEXT",
            "status": "TEXT",
            "mode": "TEXT DEFAULT 'B'",
            "user_uci": "TEXT",
            "elapsed_ms": "INTEGER",
            "attempts": "INTEGER DEFAULT 1",
            "last_seen": "INTEGER",
            "next_review": "INTEGER",
            "created_at": "INTEGER",
        }
        for col, col_def in needed_cols.items():
            if col not in existing:
                conn.execute(f"ALTER TABLE trainer_progress ADD COLUMN {col} {col_def}")
                existing.add(col)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tp_fen ON trainer_progress(fen)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tp_hash ON trainer_progress(task_hash)")
        return existing

    def _find_col(
        self,
        cols: list[str],
        exact_candidates: list[str],
        substr_candidates: list[str] | None = None,
    ) -> str | None:
        lower_map = {c.lower(): c for c in cols}
        for cand in exact_candidates:
            if cand.lower() in lower_map:
                return lower_map[cand.lower()]
        if substr_candidates:
            for sub in substr_candidates:
                for c in cols:
                    if sub.lower() in c.lower():
                        return c
        return None

    def _resolve_blunder_cols(self, cols: list[str]) -> dict[str, str | None]:
        return {
            "fen": self._find_col(
                cols,
                ["fen_before", "fen", "before_fen", "pos_fen", "position", "board_fen"],
                ["fen"],
            ),
            "played": self._find_col(
                cols,
                [
                    "played_uci", "move_uci", "played_move", "user_move",
                    "actual_move", "played", "move", "uci",
                    "played_san", "move_san", "san",
                ],
                ["play", "user_move", "actual"],
            ),
            "best": self._find_col(
                cols,
                ["best_uci", "best_move", "engine_move", "best", "best_san", "engine_best"],
                ["best", "engine"],
            ),
            "cp_loss": self._find_col(
                cols,
                ["cp_loss", "eval_loss", "centipawn_loss", "loss", "cp_diff"],
                ["loss", "diff"],
            ),
            "ply": self._find_col(
                cols,
                ["ply", "half_move", "move_ply", "move_num", "move_number"],
                ["ply", "move_num"],
            ),
            "tag": self._find_col(
                cols,
                ["pattern_tag", "tag", "pattern", "category", "error_type"],
                ["pattern", "tag"],
            ),
            "url": self._find_col(
                cols,
                ["game_url", "url", "game_id", "link"],
                ["url", "game_id"],
            ),
            "clock": self._find_col(
                cols,
                ["clock", "clock_after", "clock_before", "time_left", "rem_time", "remaining_time", "sec_left"],
                ["clock", "time_left", "rem_time"],
            ),
        }

    def _resolve_game_cols(self, cols: list[str]) -> dict[str, str | None]:
        return {
            "url": self._find_col(cols, ["url", "game_url", "link", "id"], ["url"]),
            "opponent": self._find_col(
                cols,
                ["opponent", "opp_name", "opponent_name", "opp_username", "opponent_username"],
                ["opp_name", "opponent"],
            ),
            "white": self._find_col(cols, ["white", "white_username", "white_player"]),
            "black": self._find_col(cols, ["black", "black_username", "black_player"]),
            "opp_rating": self._find_col(cols, ["opp_rating", "opponent_rating", "rating_opp"], ["opp_rating"]),
            "white_rating": self._find_col(cols, ["white_rating", "white_elo"]),
            "black_rating": self._find_col(cols, ["black_rating", "black_elo"]),
            "my_color": self._find_col(cols, ["my_color", "side", "color", "player_color"], ["color", "side"]),
            "my_score": self._find_col(cols, ["my_score", "score", "points", "my_result", "result", "outcome"], ["score", "result"]),
            "acpl": self._find_col(cols, ["acpl", "my_acpl", "avg_cpl"], ["acpl", "cpl"]),
            "eco": self._find_col(cols, ["eco", "opening_eco"], ["eco"]),
            "opening": self._find_col(cols, ["opening", "opening_name"], ["opening"]),
            "termination": self._find_col(
                cols,
                ["termination", "end_reason", "status", "reason", "result_reason", "pgn"],
                ["terminat", "reason", "status"],
            ),
            "ts": self._find_col(
                cols,
                ["end_time", "played_at", "timestamp", "created_at", "date", "utc_date"],
                ["time", "date"],
            ),
        }

    def _parse_ts(self, raw_ts: Any) -> int | None:
        if raw_ts is None:
            return None
        if isinstance(raw_ts, (int, float)):
            val = int(raw_ts)
            return val // 1000 if val > 10_000_000_000 else val
        s = str(raw_ts).strip()
        if not s:
            return None
        if s.isdigit():
            val = int(s)
            return val // 1000 if val > 10_000_000_000 else val
        try:
            iso = s.replace("Z", "+00:00").replace(".", "-")
            return int(dt.datetime.fromisoformat(iso).timestamp())
        except Exception:
            return None

    def _format_ts(self, ts: int | None) -> str:
        if not ts:
            return "—"
        try:
            return dt.datetime.fromtimestamp(ts).strftime("%d.%m %H:%M")
        except Exception:
            return "—"

    def _fen_board_key(self, fen: str) -> str:
        parts = str(fen or "").strip().split()
        return " ".join(parts[:4]) if len(parts) >= 4 else str(fen or "").strip()

    def _to_uci(self, fen: str, move_str: str | None) -> str:
        if not move_str:
            return ""
        mv = str(move_str).strip()
        if re.fullmatch(r"[a-h][1-8][a-h][1-8][qrbnQRBN]?", mv):
            return mv.lower()
        if chess is not None and fen:
            try:
                board = chess.Board(fen)
                return board.parse_san(mv).uci()
            except Exception:
                pass
        return mv

    def _to_san(self, fen: str, uci_str: str | None) -> str:
        if not uci_str:
            return ""
        if chess is not None and fen:
            try:
                board = chess.Board(fen)
                mv = chess.Move.from_uci(uci_str)
                if mv in board.legal_moves:
                    return board.san(mv)
            except Exception:
                pass
        return uci_str

    def _format_pv(self, fen: str, pv_ucis: list[str], max_plies: int = 6) -> str:
        if not pv_ucis:
            return ""
        moves = pv_ucis[:max_plies]
        if chess is None:
            return " ".join(moves)
        try:
            board = chess.Board(fen)
            parts: list[str] = []
            for idx, uci in enumerate(moves):
                mv = chess.Move.from_uci(uci)
                if mv not in board.legal_moves:
                    break
                san = board.san(mv)
                if board.turn == chess.WHITE:
                    parts.append(f"{board.fullmove_number}. {san}")
                elif idx == 0:
                    parts.append(f"{board.fullmove_number}... {san}")
                else:
                    parts.append(san)
                board.push(mv)
            return " ".join(parts)
        except Exception:
            return " ".join(moves)

    def _normalize_blunder_row(self, row: dict[str, Any], b_cols: dict[str, str | None]) -> dict[str, Any]:
        fen = str(row.get(b_cols["fen"]) or "").strip() if b_cols["fen"] else ""
        if not fen:
            for val in row.values():
                s = str(val or "")
                if s.count("/") == 7 and (" w " in s or " b " in s):
                    fen = s.strip()
                    break

        raw_played = str(row.get(b_cols["played"]) or "").strip() if b_cols["played"] else ""
        raw_best = str(row.get(b_cols["best"]) or "").strip() if b_cols["best"] else ""
        played_uci = self._to_uci(fen, raw_played)
        best_uci = self._to_uci(fen, raw_best)

        cp_val = row.get(b_cols["cp_loss"]) if b_cols["cp_loss"] else None
        if cp_val is None and "eval_before" in row and "eval_after" in row:
            try:
                cp_val = abs(float(row["eval_before"]) - float(row["eval_after"]))
            except Exception:
                cp_val = 150

        parts = fen.split()
        side = parts[1] if len(parts) >= 2 else "w"

        return {
            "fen": fen,
            "side": side,
            "played_uci": played_uci,
            "best_uci": best_uci,
            "played_label": self._to_san(fen, played_uci) or raw_played or played_uci or "?",
            "best_label": self._to_san(fen, best_uci) or raw_best or best_uci or "?",
            "cp_loss": int(float(cp_val)) if cp_val is not None else 150,
            "ply": row.get(b_cols["ply"]) if b_cols["ply"] else row.get("ply", "?"),
            "pattern_tag": str(row.get(b_cols["tag"]) or "blunder") if b_cols["tag"] else "blunder",
            "game_url": row.get(b_cols["url"]) if b_cols["url"] else row.get("game_url", ""),
        }

    def _normalize_game_row(self, row: dict[str, Any], g_cols: dict[str, str | None]) -> dict[str, Any]:
        opp = str(row.get(g_cols["opponent"]) or "").strip() if g_cols["opponent"] else ""
        opp_rating = row.get(g_cols["opp_rating"]) if g_cols["opp_rating"] else None
        my_color = str(row.get(g_cols["my_color"]) or "").lower() if g_cols["my_color"] else ""

        w_name = str(row.get(g_cols["white"]) or "").strip() if g_cols["white"] else ""
        b_name = str(row.get(g_cols["black"]) or "").strip() if g_cols["black"] else ""
        my_name = self._my_username().lower()
        if not opp and (w_name or b_name):
            if w_name.lower() == my_name:
                opp = b_name
                my_color = my_color or "white"
                if opp_rating is None and g_cols["black_rating"]:
                    opp_rating = row.get(g_cols["black_rating"])
            else:
                opp = w_name
                my_color = my_color or "black"
                if opp_rating is None and g_cols["white_rating"]:
                    opp_rating = row.get(g_cols["white_rating"])

        raw_score = row.get(g_cols["my_score"]) if g_cols["my_score"] else None
        score_str = "—"
        score_num: float | None = None
        if raw_score is not None:
            s_low = str(raw_score).strip().lower()
            if s_low in ("1", "1.0", "win", "won"):
                score_str, score_num = "1", 1.0
            elif s_low in ("0.5", "½", "draw", "1/2-1/2", "stalemate", "repetition"):
                score_str, score_num = "½", 0.5
            elif s_low in ("0", "0.0", "loss", "lost", "resigned", "timeout", "checkmated", "abandoned"):
                score_str, score_num = "0", 0.0
            elif s_low == "1-0":
                is_w = my_color.startswith("w")
                score_str, score_num = ("1", 1.0) if is_w else ("0", 0.0)
            elif s_low == "0-1":
                is_b = my_color.startswith("b")
                score_str, score_num = ("1", 1.0) if is_b else ("0", 0.0)
            else:
                score_str = str(raw_score)

        raw_acpl = row.get(g_cols["acpl"]) if g_cols["acpl"] else None
        acpl_fmt: Any = "—"
        acpl_num: float | None = None
        if raw_acpl is not None:
            try:
                acpl_num = round(float(raw_acpl), 1)
                acpl_fmt = acpl_num
            except Exception:
                acpl_fmt = raw_acpl

        ts_num = self._parse_ts(row.get(g_cols["ts"])) if g_cols["ts"] else None

        return {
            "url": row.get(g_cols["url"]) if g_cols["url"] else "",
            "opponent": opp or "Соперник",
            "opp_rating": opp_rating or "—",
            "my_color": "white" if my_color.startswith("w") else ("black" if my_color.startswith("b") else ""),
            "my_score": score_str,
            "score_num": score_num,
            "acpl": acpl_fmt,
            "acpl_num": acpl_num,
            "eco": str(row.get(g_cols["eco"]) or "") if g_cols["eco"] else "",
            "opening": str(row.get(g_cols["opening"]) or "") if g_cols["opening"] else "",
            "termination": str(row.get(g_cols["termination"]) or "") if g_cols["termination"] else "",
            "ts": ts_num,
            "date_str": self._format_ts(ts_num),
        }

    def _resolve_python_exe(self) -> str | None:
        if CONFIG_PATH.exists():
            try:
                cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
                py_path = cfg.get("python_exe")
                if py_path and Path(py_path).exists():
                    return str(py_path)
            except Exception:
                pass

        if not getattr(sys, "frozen", False):
            return sys.executable

        found = shutil.which("python")
        if found:
            CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
            CONFIG_PATH.write_text(
                json.dumps({"python_exe": found}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            return found
        return None

    def _load_progress_map(self, conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
        self._ensure_trainer_progress_table(conn)
        rows = conn.execute(
            """
            SELECT fen, status, mode, attempts
            FROM trainer_progress
            ORDER BY COALESCE(last_seen, created_at, 0) ASC, id ASC
            """
        ).fetchall()
        prog: dict[str, dict[str, Any]] = {}
        for r in rows:
            fen = str(r["fen"] or "").strip()
            if not fen:
                continue
            item = {"status": r["status"], "attempts": r["attempts"] or 1}
            prog[fen] = item
            prog[self._fen_board_key(fen)] = item
        return prog

    # --- ОБОГАЩЕНИЕ СТАТИСТИКИ ВРЕМЕНИ ---

    def _enrich_window_time(self, conn: sqlite3.Connection, win_key: str, snap: dict[str, Any]) -> None:
        t_obj = snap.setdefault("time", {})
        if t_obj.get("timeout_count", 0) > 0 and t_obj.get("low_time_blunders", 0) > 0:
            return

        days = WINDOW_DAYS_MAP.get(win_key)
        cutoff = (int(time.time()) - days * 86400) if days is not None else None

        g_table_cols = self._table_cols(conn, "games")
        g_cols = self._resolve_game_cols(g_table_cols)

        game_rows = [dict(r) for r in conn.execute("SELECT * FROM games").fetchall()]
        norm_games = [self._normalize_game_row(r, g_cols) for r in game_rows]
        if cutoff is not None:
            norm_games = [g for g in norm_games if g["ts"] is not None and g["ts"] >= cutoff]

        if norm_games:
            timeouts = sum(
                1
                for g in norm_games
                if g["score_num"] == 0.0
                and any(k in g["termination"].lower() for k in ("time", "forfeit", "timeout", "просроч"))
            )
            if timeouts > 0:
                t_obj["timeout_count"] = timeouts
                t_obj["timeout_pct"] = round(100.0 * timeouts / len(norm_games), 1)

        b_table_cols = self._table_cols(conn, "blunders")
        b_cols = self._resolve_blunder_cols(b_table_cols)
        if b_cols["clock"]:
            where_b = [f"{b_cols['clock']} IS NOT NULL", f"CAST({b_cols['clock']} AS REAL) <= 10.0"]
            if "is_my_blunder" in b_table_cols:
                where_b.append("is_my_blunder = 1")
            if cutoff is not None and b_cols["url"] and norm_games:
                allowed_urls = {g["url"] for g in norm_games if g["url"]}
                if allowed_urls:
                    rows_b = conn.execute(
                        f"SELECT {b_cols['url']} AS u FROM blunders WHERE {' AND '.join(where_b)}"
                    ).fetchall()
                    cnt = sum(1 for r in rows_b if r["u"] in allowed_urls)
                    if cnt > 0:
                        t_obj["low_time_blunders"] = cnt
            else:
                row_cnt = conn.execute(
                    f"SELECT COUNT(*) AS c FROM blunders WHERE {' AND '.join(where_b)}"
                ).fetchone()
                if row_cnt and row_cnt["c"] > 0:
                    t_obj["low_time_blunders"] = int(row_cnt["c"])

    # --- ЧТЕНИЕ ВИТРИН ---

    def get_snapshot(self, window_key: str = "1d") -> dict[str, Any]:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT json_payload FROM ui_snapshots WHERE snapshot_key = ?",
                (f"window:{window_key}",),
            ).fetchone()
            snap = json.loads(row["json_payload"]) if row else {}
            if snap:
                self._enrich_window_time(conn, window_key, snap)
        return snap

    def get_all_windows(self) -> dict[str, Any]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT snapshot_key, json_payload FROM ui_snapshots WHERE snapshot_key LIKE 'window:%'"
            ).fetchall()
            result = {}
            for r in rows:
                w_key = r["snapshot_key"].split(":", 1)[1]
                snap = json.loads(r["json_payload"])
                self._enrich_window_time(conn, w_key, snap)
                result[w_key] = snap
        return result

    def get_global(self, key: str) -> dict[str, Any]:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT json_payload FROM ui_snapshots WHERE snapshot_key = ?",
                (f"global:{key}",),
            ).fetchone()
            return json.loads(row["json_payload"]) if row else {}

    # --- СОПЕРНИКИ ПО ОКНАМ И ИХ ПАРТИИ ---

    def get_opponents_by_window(self, window_key: str = "90d") -> dict[str, Any]:
        thresholds = {
            "1d": (2, 45.0),
            "7d": (2, 40.0),
            "30d": (3, 35.0),
            "90d": (4, 35.0),
            "365d": (5, 30.0),
        }
        min_games, max_pct = thresholds.get(window_key, (3, 35.0))
        days = WINDOW_DAYS_MAP.get(window_key)
        cutoff = (int(time.time()) - days * 86400) if days is not None else None

        with closing(self._connect()) as conn:
            g_table_cols = self._table_cols(conn, "games")
            if not g_table_cols:
                return {"min_games": min_games, "max_pct": max_pct, "items": []}
            g_cols = self._resolve_game_cols(g_table_cols)
            rows = [dict(r) for r in conn.execute("SELECT * FROM games").fetchall()]

        stats: dict[str, dict[str, Any]] = {}
        for r in rows:
            ng = self._normalize_game_row(r, g_cols)
            if cutoff is not None and (ng["ts"] is None or ng["ts"] < cutoff):
                continue
            opp = ng["opponent"]
            if not opp or opp == "Соперник" or ng["score_num"] is None:
                continue
            st = stats.setdefault(
                opp,
                {"opponent": opp, "games": 0, "wins": 0, "draws": 0, "losses": 0, "pts": 0.0, "acpls": []},
            )
            st["games"] += 1
            st["pts"] += ng["score_num"]
            if ng["score_num"] == 1.0:
                st["wins"] += 1
            elif ng["score_num"] == 0.5:
                st["draws"] += 1
            else:
                st["losses"] += 1
            if ng["acpl_num"] is not None:
                st["acpls"].append(ng["acpl_num"])

        items = []
        for st in stats.values():
            if st["games"] >= min_games:
                pct = round(100.0 * st["pts"] / st["games"], 1)
                if pct <= max_pct:
                    avg_acpl = round(sum(st["acpls"]) / len(st["acpls"]), 1) if st["acpls"] else "—"
                    items.append({
                        "opponent": st["opponent"],
                        "games": st["games"],
                        "wins": st["wins"],
                        "draws": st["draws"],
                        "losses": st["losses"],
                        "score_pct": pct,
                        "avg_acpl": avg_acpl,
                    })

        items.sort(key=lambda x: (x["score_pct"], -x["games"]))
        return {"min_games": min_games, "max_pct": max_pct, "items": items[:50]}

    def get_opponent_games(self, opponent: str, window_key: str = "365d") -> dict[str, Any]:
        days = WINDOW_DAYS_MAP.get(window_key)
        cutoff = (int(time.time()) - days * 86400) if days is not None else None
        target_opp = opponent.strip().lower()

        with closing(self._connect()) as conn:
            g_table_cols = self._table_cols(conn, "games")
            b_table_cols = self._table_cols(conn, "blunders")
            g_cols = self._resolve_game_cols(g_table_cols)
            b_cols = self._resolve_blunder_cols(b_table_cols)

            rows = [dict(r) for r in conn.execute("SELECT * FROM games").fetchall()]
            matched_games = []
            for r in rows:
                ng = self._normalize_game_row(r, g_cols)
                if ng["opponent"].strip().lower() != target_opp:
                    continue
                if cutoff is not None and (ng["ts"] is None or ng["ts"] < cutoff):
                    continue
                matched_games.append(ng)

            matched_games.sort(key=lambda g: g["ts"] or 0, reverse=True)

            if b_table_cols and b_cols["url"]:
                my_b = "AND is_my_blunder = 1" if "is_my_blunder" in b_table_cols else ""
                b_counts = {
                    r["u"]: r["c"]
                    for r in conn.execute(
                        f"SELECT {b_cols['url']} AS u, COUNT(*) AS c FROM blunders WHERE 1=1 {my_b} GROUP BY {b_cols['url']}"
                    ).fetchall()
                }
                for g in matched_games:
                    g["blunders_count"] = b_counts.get(g["url"], 0)

        wins = sum(1 for g in matched_games if g["score_num"] == 1.0)
        draws = sum(1 for g in matched_games if g["score_num"] == 0.5)
        losses = sum(1 for g in matched_games if g["score_num"] == 0.0)
        total = len(matched_games)
        score_pct = round(100.0 * (wins + 0.5 * draws) / total, 1) if total else 0.0

        return {
            "opponent": opponent,
            "total": total,
            "wins": wins,
            "draws": draws,
            "losses": losses,
            "score_pct": score_pct,
            "games": matched_games,
        }

    # --- ТРЕНАЖЁР И ФИЛЬТРЫ ПОЗИЦИЙ ---

    def get_positions_by_filter(
        self,
        eco: str | None = None,
        side: str | None = None,
        pattern: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        with closing(self._connect()) as conn:
            b_table_cols = self._table_cols(conn, "blunders")
            g_table_cols = self._table_cols(conn, "games")
            if not b_table_cols:
                return []

            prog_map = self._load_progress_map(conn)
            b_cols = self._resolve_blunder_cols(b_table_cols)
            g_cols = self._resolve_game_cols(g_table_cols)

            where_parts: list[str] = []
            params: list[Any] = []

            if "is_my_blunder" in b_table_cols:
                where_parts.append("b.is_my_blunder = 1")
            if b_cols["fen"]:
                where_parts.append(f"b.{b_cols['fen']} IS NOT NULL AND b.{b_cols['fen']} != ''")
            if b_cols["played"]:
                where_parts.append(f"b.{b_cols['played']} IS NOT NULL AND b.{b_cols['played']} != ''")
            if b_cols["best"]:
                where_parts.append(f"b.{b_cols['best']} IS NOT NULL AND b.{b_cols['best']} != ''")
            if pattern and b_cols["tag"]:
                where_parts.append(f"b.{b_cols['tag']} = ?")
                params.append(pattern)

            join_sql = ""
            if (eco or (side and side != "all")) and b_cols["url"] and g_cols["url"]:
                join_sql = f"LEFT JOIN games g ON b.{b_cols['url']} = g.{g_cols['url']}"
                if eco and g_cols["eco"]:
                    where_parts.append(f"g.{g_cols['eco']} = ?")
                    params.append(eco)
                if side and side != "all" and g_cols["my_color"]:
                    where_parts.append(f"LOWER(g.{g_cols['my_color']}) LIKE ?")
                    params.append(f"{side.lower()[0]}%")

            order_col = f"b.{b_cols['cp_loss']} DESC" if b_cols["cp_loss"] else "b.rowid DESC"
            where_sql = f"WHERE {' AND '.join(where_parts)}" if where_parts else ""

            rows = conn.execute(
                f"""
                SELECT b.*
                FROM blunders b
                {join_sql}
                {where_sql}
                ORDER BY {order_col}
                LIMIT ?
                """,
                (*params, int(limit) * 3),
            ).fetchall()

        result: list[dict[str, Any]] = []
        for r in rows:
            norm = self._normalize_blunder_row(dict(r), b_cols)
            if not norm["fen"] or not norm["played_uci"] or not norm["best_uci"]:
                continue
            if norm["played_uci"] == norm["best_uci"]:
                continue
            saved = prog_map.get(norm["fen"]) or prog_map.get(self._fen_board_key(norm["fen"]))
            norm["slot_index"] = len(result) + 1
            norm["status"] = saved["status"] if saved else "pending"
            norm["attempts"] = saved["attempts"] if saved else 0
            result.append(norm)
            if len(result) >= int(limit):
                break
        return result

    def get_trainer_deck(self) -> list[dict[str, Any]]:
        with closing(self._connect()) as conn:
            prog_map = self._load_progress_map(conn)
            tables = {
                r[0]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            if "ui_trainer_deck" in tables:
                rows = conn.execute(
                    "SELECT * FROM ui_trainer_deck ORDER BY slot_index ASC"
                ).fetchall()
                if rows:
                    deck = []
                    for r in rows:
                        item = dict(r)
                        fen = str(item.get("fen") or "").strip()
                        item["played_uci"] = self._to_uci(fen, item.get("played_uci"))
                        item["best_uci"] = self._to_uci(fen, item.get("best_uci"))
                        saved = prog_map.get(fen) or prog_map.get(self._fen_board_key(fen))
                        item["status"] = saved["status"] if saved else "pending"
                        item["attempts"] = saved["attempts"] if saved else 0
                        deck.append(item)
                    return deck

        return self.get_positions_by_filter(limit=20)

    def save_trainer_result(
        self,
        fen: str,
        best_uci: str,
        mode: str,
        status: str,
        user_uci: str | None = None,
        elapsed_ms: int | None = None,
        task_type: str = "blunder_deck",
    ) -> bool:
        clean_fen = str(fen or "").strip()
        if not clean_fen:
            return False
        now_ts = int(time.time())
        next_review = now_ts + (86400 if status in ("solved", "understood") else 14400)
        task_hash = hashlib.sha256(f"{self._fen_board_key(clean_fen)}:{mode}".encode()).hexdigest()[:24]

        with closing(self._connect()) as conn:
            self._ensure_trainer_progress_table(conn)
            with conn:
                existing = conn.execute(
                    "SELECT id, attempts FROM trainer_progress WHERE task_hash = ? OR fen = ? ORDER BY id DESC LIMIT 1",
                    (task_hash, clean_fen),
                ).fetchone()
                if existing:
                    conn.execute(
                        """
                        UPDATE trainer_progress
                        SET task_hash = ?,
                            fen = ?,
                            status = ?,
                            mode = ?,
                            user_uci = ?,
                            elapsed_ms = ?,
                            attempts = COALESCE(attempts, 0) + 1,
                            last_seen = ?,
                            next_review = ?
                        WHERE id = ?
                        """,
                        (
                            task_hash,
                            clean_fen,
                            status,
                            mode,
                            user_uci,
                            elapsed_ms,
                            now_ts,
                            next_review,
                            existing["id"],
                        ),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO trainer_progress
                            (task_hash, task_type, fen, status, mode, user_uci, elapsed_ms, attempts, last_seen, next_review, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
                        """,
                        (
                            task_hash,
                            task_type,
                            clean_fen,
                            status,
                            mode,
                            user_uci,
                            elapsed_ms,
                            now_ts,
                            next_review,
                            now_ts,
                        ),
                    )
        return True

    # --- ДВИЖОК STOCKFISH И МНОГОХОДОВАЯ ПРОВЕРКА ЗАДАЧ ---

    def _run_stockfish_uci(self, fen: str, depth: int = 16) -> dict[str, Any]:
        sf = self._engine.evaluate(fen, depth=depth)
        if not sf.get("ok"):
            return sf

        best_move = sf["best_uci"]
        stm_cp = sf["stm_cp"]
        stm_mate = sf["stm_mate"]
        pv_moves = sf["pv"]

        parts = fen.split()
        is_white_turn = len(parts) < 2 or parts[1] == "w"
        sign = 1 if is_white_turn else -1

        if stm_mate is not None:
            white_mate = stm_mate * sign
            eval_text = f"Мат в {abs(stm_mate)} ({'белым' if white_mate > 0 else 'чёрным'})"
            numeric_stm = (10000 - abs(stm_mate) * 15) if stm_mate > 0 else (-10000 + abs(stm_mate) * 15)
            white_cp = numeric_stm * sign
        elif stm_cp is not None:
            white_cp = stm_cp * sign
            numeric_stm = stm_cp
            eval_text = f"{white_cp / 100.0:+.2f}"
        else:
            white_cp = 0
            numeric_stm = 0
            eval_text = "0.00"

        eval_bar_pct = round(
            50.0 + 50.0 * (2.0 / (1.0 + math.exp(-0.004 * max(-2500, min(2500, white_cp)))) - 1.0),
            1,
        )
        best_san = self._to_san(fen, best_move)
        pv_line = self._format_pv(fen, pv_moves, max_plies=6)

        return {
            "ok": True,
            "best_uci": best_move,
            "best_san": best_san,
            "stm_score": numeric_stm,
            "eval_cp": white_cp,
            "eval_text": eval_text,
            "eval_bar_pct": eval_bar_pct,
            "pv": pv_moves,
            "pv_line": pv_line,
        }

    def analyze_position(self, fen: str, depth: int = 18) -> dict[str, Any]:
        return self._run_stockfish_uci(fen, depth=depth)

    def evaluate_trainer_step(
        self,
        fen: str,
        user_uci: str,
        expected_best_uci: str | None = None,
        step_num: int = 1,
        min_user_moves: int = 3,
    ) -> dict[str, Any]:
        sf = self._run_stockfish_uci(fen, depth=16)
        if not sf.get("ok"):
            is_ok = bool(expected_best_uci and user_uci == expected_best_uci)
            return {
                "ok": True,
                "is_correct": is_ok,
                "finished": True,
                "best_uci": expected_best_uci or "",
                "best_san": self._to_san(fen, expected_best_uci),
                "user_san": self._to_san(fen, user_uci),
                "pv_line": "",
                "eval_text": "—",
                "eval_bar_pct": 50,
            }

        best_uci = sf["best_uci"]
        best_san = sf["best_san"]
        user_san = self._to_san(fen, user_uci)
        pv = sf.get("pv") or [best_uci]

        is_correct = user_uci == best_uci or (expected_best_uci is not None and user_uci == expected_best_uci)
        alt_accepted = False

        if not is_correct and chess is not None:
            try:
                b_test = chess.Board(fen)
                mv_test = chess.Move.from_uci(user_uci)
                if mv_test in b_test.legal_moves:
                    b_test.push(mv_test)
                    if b_test.is_checkmate():
                        is_correct = True
                    else:
                        sf_after = self._run_stockfish_uci(b_test.fen(), depth=14)
                        if sf_after.get("ok"):
                            user_stm_score = -int(sf_after["stm_score"])
                            best_stm_score = int(sf["stm_score"])
                            if (best_stm_score - user_stm_score) <= 65 or (best_stm_score >= 9000 and user_stm_score >= 9000):
                                is_correct = True
                                alt_accepted = True
            except Exception:
                pass

        if not is_correct:
            return {
                "ok": True,
                "is_correct": False,
                "finished": True,
                "best_uci": best_uci,
                "best_san": best_san,
                "user_san": user_san,
                "pv_line": sf.get("pv_line", ""),
                "eval_text": sf.get("eval_text", "—"),
                "eval_bar_pct": sf.get("eval_bar_pct", 50),
            }

        if chess is None:
            return {
                "ok": True,
                "is_correct": True,
                "alt_accepted": alt_accepted,
                "finished": True,
                "best_uci": best_uci,
                "best_san": best_san,
                "user_san": user_san,
                "pv_line": sf.get("pv_line", ""),
                "eval_text": sf.get("eval_text", "—"),
                "eval_bar_pct": sf.get("eval_bar_pct", 50),
            }

        board = chess.Board(fen)
        mv_user = chess.Move.from_uci(user_uci)
        board.push(mv_user)

        if board.is_game_over():
            return {
                "ok": True,
                "is_correct": True,
                "alt_accepted": alt_accepted,
                "finished": True,
                "finish_reason": "Мат! Позиция полностью решена." if board.is_checkmate() else "Партия завершена.",
                "fen_after_user": board.fen(),
                "best_uci": best_uci,
                "best_san": best_san,
                "user_san": user_san,
                "pv_line": sf.get("pv_line", ""),
                "eval_text": sf.get("eval_text", "—"),
                "eval_bar_pct": sf.get("eval_bar_pct", 50),
            }

        opp_uci: str | None = None
        next_best_uci: str | None = None
        if user_uci == best_uci and len(pv) >= 2:
            cand_opp = chess.Move.from_uci(pv[1])
            if cand_opp in board.legal_moves:
                opp_uci = pv[1]
                if len(pv) >= 3:
                    next_best_uci = pv[2]

        if not opp_uci:
            sf_opp = self._run_stockfish_uci(board.fen(), depth=16)
            if sf_opp.get("ok"):
                opp_uci = sf_opp["best_uci"]
                opp_pv = sf_opp.get("pv") or []
                if len(opp_pv) >= 2:
                    next_best_uci = opp_pv[1]

        if not opp_uci:
            return {
                "ok": True,
                "is_correct": True,
                "alt_accepted": alt_accepted,
                "finished": True,
                "fen_after_user": board.fen(),
                "best_uci": best_uci,
                "best_san": best_san,
                "user_san": user_san,
                "pv_line": sf.get("pv_line", ""),
                "eval_text": sf.get("eval_text", "—"),
                "eval_bar_pct": sf.get("eval_bar_pct", 50),
            }

        mv_opp = chess.Move.from_uci(opp_uci)
        opp_san = board.san(mv_opp)
        opp_is_capture = board.is_capture(mv_opp)
        board.push(mv_opp)
        fen_after_opp = board.fen()

        tactical_dust_settled = (not board.is_check()) and (not opp_is_capture)
        finished = (
            board.is_game_over()
            or (step_num >= int(min_user_moves) and tactical_dust_settled)
            or step_num >= 5
        )

        return {
            "ok": True,
            "is_correct": True,
            "alt_accepted": alt_accepted,
            "finished": finished,
            "finish_reason": (
                f"Выполнено {step_num} точных ходов — позиция стала ясной!"
                if finished
                else ""
            ),
            "fen_after_opp": fen_after_opp,
            "opp_uci": opp_uci,
            "opp_san": opp_san,
            "next_best_uci": next_best_uci,
            "best_uci": best_uci,
            "best_san": best_san,
            "user_san": user_san,
            "pv_line": sf.get("pv_line", ""),
            "eval_text": sf.get("eval_text", "—"),
            "eval_bar_pct": sf.get("eval_bar_pct", 50),
        }

    # --- РАЗБОР ПАРТИЙ ПО ОКНАМ ---

    def get_recent_games(self, window_key: str = "90d", limit: int = 80) -> list[dict[str, Any]]:
        days = WINDOW_DAYS_MAP.get(window_key)
        cutoff = (int(time.time()) - days * 86400) if days is not None else None

        with closing(self._connect()) as conn:
            g_table_cols = self._table_cols(conn, "games")
            g_cols = self._resolve_game_cols(g_table_cols)
            rows = [dict(r) for r in conn.execute("SELECT * FROM games").fetchall()]

        games = [self._normalize_game_row(r, g_cols) for r in rows]
        if cutoff is not None:
            games = [g for g in games if g["ts"] is not None and g["ts"] >= cutoff]

        games.sort(key=lambda g: g["ts"] or 0, reverse=True)
        return games[: int(limit)]

    def get_game_review(self, game_url: str) -> dict[str, Any]:
        with closing(self._connect()) as conn:
            g_table_cols = self._table_cols(conn, "games")
            b_table_cols = self._table_cols(conn, "blunders")
            g_cols = self._resolve_game_cols(g_table_cols)
            b_cols = self._resolve_blunder_cols(b_table_cols)

            g_url_col = g_cols["url"] or "url"
            b_url_col = b_cols["url"] or "game_url"

            game = conn.execute(
                f"SELECT * FROM games WHERE {g_url_col} = ? LIMIT 1",
                (game_url,),
            ).fetchone()
            blunders = conn.execute(
                f"SELECT * FROM blunders WHERE {b_url_col} = ? ORDER BY rowid ASC",
                (game_url,),
            ).fetchall()
        return {
            "game": self._normalize_game_row(dict(game), g_cols) if game else {},
            "blunders": [self._normalize_blunder_row(dict(b), b_cols) for b in blunders],
        }

    # --- СЕРВИС И ОКНО ---

    def set_compact_mode(self, enabled: bool) -> None:
        if not webview.windows:
            return
        win = webview.windows[0]
        if enabled:
            win.resize(420, 680)
            win.on_top = True
        else:
            win.on_top = False
            win.resize(1320, 860)

    def run_pipeline_async(self) -> dict[str, Any]:
        with self._pipeline_lock:
            if self._pipeline_running:
                return {"started": False, "error": "Пайплайн уже выполняется."}
            py_exe = self._resolve_python_exe()
            if not py_exe:
                return {
                    "started": False,
                    "error": "Укажи путь к python.exe в data/config.json (ключ python_exe).",
                }
            self._pipeline_running = True

        def _worker() -> None:
            ok = False
            msg = ""
            try:
                run_script = BASE_DIR / "pipeline" / "run.py"
                if not run_script.exists():
                    run_script = BASE_DIR / "src" / "build_ui_data.py"

                res = subprocess.run(
                    [py_exe, str(run_script)],
                    cwd=str(BASE_DIR),
                    capture_output=True,
                    text=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                ok = res.returncode == 0
                msg = (res.stdout or res.stderr)[-700:]
            except Exception as exc:
                msg = str(exc)
            finally:
                with self._pipeline_lock:
                    self._pipeline_running = False
                if webview.windows:
                    payload = json.dumps({"ok": ok, "log": msg}, ensure_ascii=False)
                    webview.windows[0].evaluate_js(f"window.onPipelineFinished && window.onPipelineFinished({payload});")

        Thread(target=_worker, daemon=True).start()
        return {"started": True}

    # --- МУЛЬТИПОЛЬЗОВАТЕЛЬСКИЙ ПРОФИЛЬ И УДАЛЁННЫЙ ЗАПУСК ---

    def get_user_profile(self) -> dict[str, Any]:
        return self._profile.get_profile()

    def set_user_profile(self, username: str, provider: str, time_class: str, token: str = "") -> dict[str, Any]:
        self._profile.set_profile(username, provider, time_class, token)
        return {"ok": True, "profile": self._profile.get_profile()}

    def trigger_user_pipeline(self) -> dict[str, Any]:
        prof = self._profile.get_profile()
        if not prof.get("username"):
            return {"ok": False, "error": "Сначала укажите username."}
        token = prof.get("github_token") or ""
        if not token:
            return {"ok": False, "error": "Нужен GitHub token с правом workflow."}
        ok, msg = self._profile.trigger_workflow(token, prof["username"], prof["provider"], prof["time_class"])
        return {"ok": ok, "message": msg}

    def refresh_mobile_snapshot(self) -> dict[str, Any]:
        prof = self._profile.get_profile()
        username = prof.get("username")
        provider = prof.get("provider", "chesscom")
        tc = prof.get("time_class", "bullet")
        if not username:
            return {"ok": False, "error": "Профиль не задан."}
        uid = self._profile.resolve_user_id(username, provider)
        if not uid:
            return {"ok": False, "error": "Пользователь ещё не создан в БД. Запустите конвейер."}
        try:
            snap = self._profile.download_mobile_snapshot_from_github(uid, tc)
            return {"ok": True, "user_id": uid, "snapshot": snap}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def get_mobile_snapshot(self) -> dict[str, Any]:
        prof = self._profile.get_profile()
        username = prof.get("username")
        provider = prof.get("provider", "chesscom")
        tc = prof.get("time_class", "bullet")
        if not username:
            return {}
        uid = self._profile.resolve_user_id(username, provider)
        if not uid:
            return {}
        try:
            return self._profile.load_mobile_snapshot(uid, tc)
        except Exception:
            return {}

    def run_user_pipeline_async(self) -> dict[str, Any]:
        with self._pipeline_lock:
            if self._pipeline_running:
                return {"started": False, "error": "Пайплайн уже выполняется."}
            py_exe = self._resolve_python_exe()
            if not py_exe:
                return {"started": False, "error": "Укажи путь к python.exe в data/config.json (ключ python_exe)."}
            prof = self._profile.get_profile()
            username = prof.get("username") or ""
            provider = prof.get("provider") or "local"
            tc = prof.get("time_class") or "bullet"
            self._pipeline_running = True

        def _worker() -> None:
            ok = False
            msg = ""
            try:
                run_script = BASE_DIR / "src" / "run.py"
                if not run_script.exists():
                    run_script = BASE_DIR / "run.py"
                cmd = [py_exe, str(run_script), "--keep-going"]
                if username:
                    cmd += ["--username", username, "--provider", provider, "--time-class", tc]
                res = subprocess.run(
                    cmd,
                    cwd=str(BASE_DIR),
                    capture_output=True,
                    text=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                ok = res.returncode == 0
                msg = (res.stdout or res.stderr)[-700:]
            except Exception as exc:
                msg = str(exc)
            finally:
                with self._pipeline_lock:
                    self._pipeline_running = False
                if webview.windows:
                    payload = json.dumps({"ok": ok, "log": msg}, ensure_ascii=False)
                    webview.windows[0].evaluate_js(f"window.onPipelineFinished && window.onPipelineFinished({payload});")

        Thread(target=_worker, daemon=True).start()
        return {"started": True}


if __name__ == "__main__":
    api = DesktopAPI()
    webview.create_window(
        title="Chess Analytics — Ayrat_1986",
        url=str(UI_PATH),
        js_api=api,
        width=1320,
        height=860,
        min_size=(400, 620),
        background_color="#161512",
    )
    webview.start()