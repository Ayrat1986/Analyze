# ============================================================
# analysis/openings/advice.py — Советы и резюме (v28.1)
# generate_advice() + build_summary()
# FIX: Конвертация UCI -> SAN в линиях, порог мин. выборки (N>=10 / N>=5)
# ============================================================
import re

_UCI_RE = re.compile(r"^[a-h][1-8][a-h][1-8][qrbnQRBN]?$")


def _line_to_san(raw_line: str) -> str:
    """Переводит строку ходов из UCI (1.e2e4 d7d5...) в читаемый SAN (1.e4 d5...)."""
    if not raw_line:
        return ""
    cleaned = re.sub(r"\{[^}]*\}", " ", raw_line)
    cleaned = re.sub(r"\([^)]*\)", " ", cleaned)
    tokens = cleaned.split()

    plies = []
    for tok in tokens:
        if tok in ("1-0", "0-1", "1/2-1/2", "*"):
            break
        if re.match(r"^\d+\.(\.\.)?$", tok):
            continue
        tok = re.sub(r"^\d+\.(\.\.)?", "", tok)
        if tok:
            plies.append(tok)

    if not plies:
        return raw_line

    if any(_UCI_RE.match(t) for t in plies):
        try:
            import chess

            board = chess.Board()
            san_plies = []
            for tok in plies:
                move = chess.Move.from_uci(tok.lower())
                if move not in board.legal_moves:
                    break
                san_plies.append(board.san(move))
                board.push(move)
            if san_plies:
                plies = san_plies
        except Exception:
            pass

    parts = []
    for i in range(0, len(plies), 2):
        move_no = i // 2 + 1
        w_m = plies[i]
        b_m = plies[i + 1] if i + 1 < len(plies) else ""
        parts.append(f"{move_no}.{w_m} {b_m}".strip())
    return " ".join(parts)


def generate_advice(r):
    """Советы по метрикам одного дебюта с учётом статистической значимости."""
    advice = []
    total_games = r.get("total", 0)

    if total_games >= 10 and r["acpl_mid"] > r["acpl_op"] + 15:
        advice.append("Проблема — переход в миттельшпиль. Учи планы на 10–15 ходу.")

    if total_games >= 10 and r.get("acpl_loss_mid") and r.get("acpl_win_mid"):
        diff = r["acpl_loss_mid"] - r["acpl_win_mid"]
        if diff > 20:
            advice.append(
                f"В поражениях миттельшпиль ACPL {r['acpl_loss_mid']:.0f}, "
                f"в победах — {r['acpl_win_mid']:.0f}. Разница — {diff:.0f} CP."
            )

    if total_games >= 10 and r["winrate"] < 45:
        advice.append("Winrate ниже 45%. Проверь линии в этом дебюте.")

    if total_games >= 10 and r["timeout_pct"] > 30:
        advice.append(f"Много просрочек ({r['timeout_pct']:.0f}%). Учи план быстрее.")

    if r.get("vulnerability_window"):
        worst = max(r["vulnerability_window"], key=lambda x: x[1])
        if worst[1] >= 4:
            advice.append(
                f"Окно уязвимости: {worst[0]} ходов ({worst[1]} зевков). "
                "Отработай именно этот переход."
            )

    if r.get("killer_line"):
        line, cnt = r["killer_line"]
        if cnt >= 3:
            san_line = _line_to_san(line)
            advice.append(f"Линия-убийца: {san_line[:52]} ({cnt} зевков). Учи её заново.")

    if r.get("point_of_no_return"):
        move_num, blunders, loss_rate = r["point_of_no_return"][0]
        if blunders >= 4 and loss_rate > 70:
            advice.append(
                f"Точка невозврата: после {move_num}-го хода ты проигрываешь "
                f"{loss_rate:.0f}% ({blunders} зевков). Остановись и упрощай."
            )

    if r.get("sliv_lines"):
        line, total_l, lost = r["sliv_lines"][0]
        pct = lost / total_l * 100 if total_l else 0
        if total_l >= 4 and pct > 50:
            san_line = _line_to_san(line)
            advice.append(
                f"Линия со сливом +3.0: {san_line[:44]} ({pct:.0f}% слито). "
                "Убери из репертуара."
            )

    color_counts = {}
    if r.get("by_color"):
        for c in r["by_color"]:
            color_counts[c[0]] = c[1]

    if r.get("dominance") and color_counts.get("Белые", 0) >= 5 and color_counts.get("Чёрные", 0) >= 5:
        w_agg = r["dominance"].get("Белые", 0)
        b_agg = r["dominance"].get("Чёрные", 0)
        if w_agg and b_agg and abs(w_agg - b_agg) > 2:
            worse = "чёрными" if w_agg > b_agg else "белыми"
            advice.append(
                f"Агрессия: белые {w_agg:.1f}, чёрные {b_agg:.1f}. Ты пассивен {worse}."
            )

    if r.get("by_color") and len(r["by_color"]) == 2:
        colors = {c[0]: c for c in r["by_color"]}
        if "Белые" in colors and "Чёрные" in colors:
            w_cnt, b_cnt = colors["Белые"][1], colors["Чёрные"][1]
            if w_cnt >= 5 and b_cnt >= 5:
                w_wr = colors["Белые"][2] / w_cnt * 100
                b_wr = colors["Чёрные"][2] / b_cnt * 100
                if abs(w_wr - b_wr) > 15:
                    worse = "чёрными" if w_wr > b_wr else "белыми"
                    advice.append(
                        f"За белых {w_wr:.0f}%, за чёрных {b_wr:.0f}%. Проблема — игра {worse}."
                    )

    for rng, cnt, wins, acpl in r.get("by_rating", []):
        if rng in ("2600-2700", "2700+") and cnt >= 5:
            wr = wins / cnt * 100
            if wr < 40:
                advice.append(f"Против {rng} winrate {wr:.0f}%. Проблема — игра против сильных.")

    return advice


def build_summary(results):
    """📋 РЕЗЮМЕ ПО ВСЕМ ДЕБЮТАМ (в конце файла, фильтр N >= 10)."""
    lines = []
    lines.append("\n" + "=" * 60)
    lines.append(" 📋 РЕЗЮМЕ ПО ВСЕМ ДЕБЮТАМ (выборка N ≥ 10)")
    lines.append("=" * 60)

    reliable = [r for r in results if r.get("total", 0) >= 10]
    if len(reliable) < 3:
        reliable = [r for r in results if r.get("total", 0) >= 5] or results

    best = sorted(reliable, key=lambda x: -x["winrate"])[:3]
    lines.append("\n✅ ТОП-3 ЛУЧШИХ:")
    for r in best:
        lines.append(f"   {r['eco']}: {r['winrate']:.1f}% ({r['total']} партий)")

    worst = sorted(reliable, key=lambda x: x["winrate"])[:3]
    lines.append("\n❌ ТОП-3 ХУДШИХ:")
    for r in worst:
        lines.append(f"   {r['eco']}: {r['winrate']:.1f}% ({r['total']} партий)")

    sliv_sorted = [r for r in results if r.get("sliv") and r["sliv"][0] >= 5]
    sliv_sorted.sort(key=lambda x: -(x["sliv"][1] or 0) / x["sliv"][0])
    lines.append("\n💸 ТОП-3 ПО СЛИВУ +3.0:")
    for r in sliv_sorted[:3]:
        pct = (r["sliv"][1] or 0) / r["sliv"][0] * 100
        lines.append(f"   {r['eco']}: {pct:.0f}% слито ({r['sliv'][1]}/{r['sliv'][0]})")

    growing = []
    falling = []
    for r in reliable:
        weekly = r.get("weekly", [])
        if len(weekly) >= 3:
            first_wr = weekly[0][2] / weekly[0][1] * 100 if weekly[0][1] else 0
            last_wr = weekly[-1][2] / weekly[-1][1] * 100 if weekly[-1][1] else 0
            if last_wr - first_wr > 5:
                growing.append((r["eco"], first_wr, last_wr))
            elif last_wr - first_wr < -5:
                falling.append((r["eco"], first_wr, last_wr))

    lines.append("\n📈 РАСТУЩИЕ:")
    for eco, f, l in growing[:5]:
        lines.append(f"   {eco}: {f:.0f}% → {l:.0f}%")

    lines.append("\n📉 ПАДАЮЩИЕ:")
    for eco, f, l in falling[:5]:
        lines.append(f"   {eco}: {f:.0f}% → {l:.0f}%")

    lines.append("\n🎯 РЕКОМЕНДАЦИЯ:")
    if best:
        lines.append(f"   Играй: {', '.join(r['eco'] for r in best)}")
    if worst:
        lines.append(f"   Учи: {', '.join(r['eco'] for r in worst)}")

    lines.append("\n" + "=" * 60)
    return "\n".join(lines)