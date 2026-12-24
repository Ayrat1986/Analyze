# File: src/analysis/openings/common.py
# Repo: Ayrat1986/Analyze
# Version: v29.2
# Date: 2026-12-24
# Изменения v29.2:
#  - Добавлены get_player_for_user(user_id) и обёртка active_scope().
#  - Совместимость: оставлены PLAYER, REPORTS_DIR.
# ============================================================
import re
import chess
import _common

try:
    from core.user_scope import (
        OWNER_USER_ID,
        DEFAULT_TIME_CLASS,
        scope_where,
        validate_time_class,
    )
except Exception:
    OWNER_USER_ID = 1
    DEFAULT_TIME_CLASS = "bullet"

    def validate_time_class(tc: str) -> str:
        s = str(tc or DEFAULT_TIME_CLASS).strip().lower()
        return s or DEFAULT_TIME_CLASS

    def scope_where(user_id: int, time_class: str | None = None, alias: str = ""):
        prefix = f"{alias}." if alias else ""
        params = [int(user_id)]
        clause = f"{prefix}user_id = ?"
        if time_class is not None and str(time_class).strip() != "":
            clause += f" AND {prefix}time_class = ?"
            params.append(validate_time_class(time_class))
        return clause, params

REPORTS_DIR = str(_common.REPORTS_DIR)
PLAYER = _common.CONFIG.get("player", "")

_UCI_RE = re.compile(r"^[a-h][1-8][a-h][1-8][qrbnQRBN]?$")


def get_player_for_user(user_id: int = OWNER_USER_ID) -> str:
    """Возвращает username для указанного user_id (fallback — config.player)."""
    try:
        user = _common.get_user_by_id(int(user_id))
        if user and user.get("username"):
            return str(user["username"])
    except Exception:
        pass
    return PLAYER or ""


def active_scope(user_id: int = OWNER_USER_ID, time_class: str = DEFAULT_TIME_CLASS, alias: str = ""):
    """Единая обёртка для scope_where(user_id, time_class)."""
    return scope_where(int(user_id), validate_time_class(time_class), alias=alias)


def _parse_plies(raw_line, max_moves=20):
    """Разбирает строку ходов (UCI или SAN) и возвращает список легальных chess.Move."""
    if not raw_line:
        return []
    cleaned = re.sub(r"\{[^}]*\}", " ", str(raw_line))
    cleaned = re.sub(r"\([^)]*\)", " ", cleaned)
    raw_tokens = cleaned.split()

    tokens = []
    for tok in raw_tokens:
        if tok in ("1-0", "0-1", "1/2-1/2", "*"):
            break
        if re.match(r"^\d+\.(\.\.)?$", tok):
            continue
        tok = re.sub(r"^\d+\.(\.\.)?", "", tok)
        if tok:
            tokens.append(tok)

    board = chess.Board()
    moves = []
    for tok in tokens[:max_moves]:
        try:
            if _UCI_RE.match(tok):
                move = chess.Move.from_uci(tok.lower())
                if move not in board.legal_moves:
                    break
            else:
                move = board.parse_san(tok)
            moves.append(move)
            board.push(move)
        except Exception:
            break
    return moves


def _format_san_moves(moves, numbered=True):
    """Форматирует список chess.Move в нумерованный SAN."""
    if not moves:
        return ""
    board = chess.Board()
    san_parts = []
    for move in moves:
        san_parts.append(board.san(move))
        board.push(move)

    if not numbered:
        return " ".join(san_parts)

    formatted = []
    for i in range(0, len(san_parts), 2):
        move_no = i // 2 + 1
        w_m = san_parts[i]
        b_m = san_parts[i + 1] if i + 1 < len(san_parts) else ""
        formatted.append(f"{move_no}.{w_m} {b_m}".strip())
    return " ".join(formatted)


def _uci_to_san(uci_line, max_moves=20, numbered=True):
    """Переводит дебютную строку из UCI/SAN в '1.e4 d5 2.exd5 Qxd5' без обрыва ходов."""
    if not uci_line:
        return uci_line or "?"
    try:
        moves = _parse_plies(uci_line, max_moves=max_moves)
        if not moves:
            return str(uci_line)
        return _format_san_moves(moves, numbered=numbered)
    except Exception:
        return str(uci_line)