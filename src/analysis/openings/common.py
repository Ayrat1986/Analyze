# ============================================================
# analysis/openings/common.py (v28.2)
# Единый конвертер дебютных линий UCI/SAN -> нумерованный SAN
# ============================================================
import re
import chess
import _common

REPORTS_DIR = str(_common.REPORTS_DIR)
PLAYER = _common.CONFIG.get("player", "")

_UCI_RE = re.compile(r"^[a-h][1-8][a-h][1-8][qrbnQRBN]?$")


def _uci_to_san(uci_line, max_moves=20, numbered=True):
    """Переводит дебютную строку из UCI (или ненумерованного SAN) в '1.e4 d5 2.exd5 Qxd5'."""
    if not uci_line:
        return uci_line or "?"
    try:
        cleaned = re.sub(r"\{[^}]*\}", " ", str(uci_line))
        cleaned = re.sub(r"\([^)]*\)", " ", cleaned)
        raw_tokens = cleaned.split()

        plies = []
        for tok in raw_tokens:
            if tok in ("1-0", "0-1", "1/2-1/2", "*"):
                break
            if re.match(r"^\d+\.(\.\.)?$", tok):
                continue
            tok = re.sub(r"^\d+\.(\.\.)?", "", tok)
            if tok:
                plies.append(tok)

        if not plies:
            return uci_line

        b = chess.Board()
        san_parts = []
        for tok in plies[:max_moves]:
            try:
                if _UCI_RE.match(tok):
                    move = chess.Move.from_uci(tok.lower())
                    if move not in b.legal_moves:
                        break
                    san_parts.append(b.san(move))
                    b.push(move)
                else:
                    move = b.parse_san(tok)
                    san_parts.append(b.san(move))
                    b.push(move)
            except Exception:
                break

        if not san_parts:
            return uci_line

        if not numbered:
            return " ".join(san_parts)

        formatted = []
        for i in range(0, len(san_parts), 2):
            move_no = i // 2 + 1
            w_m = san_parts[i]
            b_m = san_parts[i + 1] if i + 1 < len(san_parts) else ""
            formatted.append(f"{move_no}.{w_m} {b_m}".strip())
        return " ".join(formatted)
    except Exception:
        return uci_line