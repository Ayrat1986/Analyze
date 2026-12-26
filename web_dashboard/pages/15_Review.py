# ============================================================
# web_dashboard/pages/15_Review.py (v26.1, multi-user, no fallback)
# Date: 2026-12-26
# Изменения:
#  - Убран try/except TypeError fallback: get_recent_games и get_game_review
#    теперь принимают user_id/time_class напрямую (см. analysis/dashboard_review.py).
#  - В кэш-ключ добавлен uid (tc в get_game_review не нужен: URL уникален).
# ============================================================
import sys
import os


def clear_pycache(start_path):
    import shutil
    for root, dirs, files in os.walk(start_path):
        for d in dirs:
            if d == '__pycache__':
                shutil.rmtree(os.path.join(root, d), ignore_errors=True)


BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC_DIR = os.path.join(BASE_DIR, "src")
clear_pycache(SRC_DIR)
clear_pycache(os.path.dirname(os.path.abspath(__file__)))

if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

import streamlit as st
import pandas as pd
import plotly.graph_objects as go
from analysis.dashboard_helpers import get_game_review, get_recent_games
from utils.db import get_active_user_id, get_active_time_class

st.set_page_config(page_title="Разбор партии", layout="wide")
st.title("🔍 Разбор партии")

uid = get_active_user_id()
tc = get_active_time_class()
st.caption(f"Активный пользователь: user_id={uid} | time_class={tc}")
st.markdown("Выбери партию из списка, чтобы увидеть её анализ: ACPL, зевки и график оценки.")


@st.cache_data(ttl=300)
def load_games(uid_: int, tc_: str):
    return get_recent_games(50, user_id=uid_, time_class=tc_)


@st.cache_data(ttl=300)
def load_review(uid_: int, tc_: str, url_: str):
    return get_game_review(url_, user_id=uid_, time_class=tc_)


games = load_games(uid, tc)
if not games:
    st.warning("Нет партий для разбора.")
    st.stop()

options = {g["label"]: g["url"] for g in games}
selected_label = st.selectbox("Выбери партию:", list(options.keys()))
selected_url = options[selected_label]

game = load_review(uid, tc, selected_url)
if not game:
    st.error("Не удалось загрузить данные партии.")
    st.stop()

res = "ПОБЕДА" if game["won"] else ("НИЧЬЯ" if game["draw"] else "ПОРАЖЕНИЕ")
st.subheader(f"{game['white']} vs {game['black']} — {res}")
st.caption(
    f"{game['eco']} {game['opening']} | "
    f"Рейтинги: {game['my_rating']} vs {game['opp_rating']} | Причина: {game['reason']}"
)

col1, col2, col3, col4 = st.columns(4)
col1.metric("ACPL общий", f"{game['acpl']:.0f}" if game['acpl'] else "—")
col2.metric("ACPL миттельшпиль", f"{game['acpl_mid']:.0f}" if game['acpl_mid'] else "—")
col3.metric("Accuracy", f"{game['accuracy']:.1f}%" if game['accuracy'] else "—")
col4.metric("Твой макс. перевес", f"+{game['max_eval_adv']/100:.1f}" if game['max_eval_adv'] else "—")

st.divider()

if game["hist"]:
    st.subheader("График оценки (Eval)")
    moves = [h[0] for h in game["hist"]]
    evals = [h[1] / 100.0 for h in game["hist"]]

    fig = go.Figure()
    fig.add_trace(go.Scatter(x=moves, y=evals, mode='lines+markers',
                             line=dict(color='#636EFA', width=2), name='Eval'))
    fig.add_hline(y=0, line_dash="dash", line_color="gray")

    blunder_moves = {b["move_num"]: b for b in game["blunders"] if b["is_my_blunder"]}
    for bm in blunder_moves:
        fig.add_vline(x=bm, line_dash="dot", line_color="red", opacity=0.5)

    fig.update_layout(
        height=400, xaxis_title="Номер хода", yaxis_title="Оценка (+ = лучше)",
        margin=dict(l=0, r=0, t=30, b=0), showlegend=False,
    )
    st.plotly_chart(fig, use_container_width=True)
else:
    st.info("Нет данных для построения графика оценки.")

st.divider()

st.subheader("📉 Твои зевки (Топ-5)")
my_blunders = [b for b in game["blunders"] if b["is_my_blunder"]]
my_blunders.sort(key=lambda x: x["loss"], reverse=True)
if not my_blunders:
    st.success("В этой партии не было зевков!")
else:
    for b in my_blunders[:5]:
        with st.expander(f"Ход {b['move_num']} ({b['move']}) — потеря {b['loss']} CP"):
            st.markdown(f"**Паттерн:** {b['pattern_tag']}")
            st.markdown(f"**Что случилось:** {b['what']}")
            st.markdown(f"**Время на ход:** {b['time_spent']} сек")
            if b.get("fen_before"):
                fen_url = b["fen_before"].replace(' ', '_')
                st.markdown(f"[🔗 Открыть позицию в Lichess](https://lichess.org/analysis/standard/{fen_url})")

st.divider()

if game["pgn"]:
    with st.expander("📄 PGN партии и Анализ"):
        st.code(game["pgn"], language="text")
        if st.button("🔬 Открыть в Анализаторе", type="primary"):
            st.session_state["analyze_pgn"] = game["pgn"]
            st.session_state["analyze_fen"] = None
            st.switch_page("pages/6_Analysis.py")