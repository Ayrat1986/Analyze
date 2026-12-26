# web_dashboard/pages/10_Opponents.py
# Version: v26.0 (multi-user scope)
# Date: 2026-12-26
# Изменения:
#  - SQL к games: opp_username + scope (user_id, time_class).
#  - SQL вынесен на query_df_scoped (работает и с Turso, и с локальной БД).
#  - В подписи показаны активные user_id/time_class.
# ============================================================
import streamlit as st
import pandas as pd
import os

st.set_page_config(page_title="Соперники", page_icon="🎭", layout="wide")
from utils.db import (
    query_df,
    query_df_scoped,
    get_active_user_id,
    get_active_time_class,
)

st.title("🎭 Психология соперников")
st.caption(
    f"Активный пользователь: user_id={get_active_user_id()} | "
    f"time_class={get_active_time_class()}"
)


def read_report(name):
    path = os.path.join(os.path.dirname(__file__), "..", "..", "reports", name)
    if not os.path.exists(path):
        return ""
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


st.subheader("🩸 Те, кто тебя раскалывает (Score < 30%)")
crushed_text = read_report("crushed_by.txt")

if crushed_text:
    rows = []
    for line in crushed_text.split("\n"):
        parts = line.split()
        if len(parts) == 7 and parts[0] not in ["Соперник", "-"]:
            try:
                rows.append({
                    "Соперник": parts[0],
                    "Рейтинг": int(parts[1]),
                    "Партий": int(parts[2]),
                    "W/D/L": parts[3],
                    "Score %": float(parts[4]),
                    "Мой ACPL": float(parts[5]),
                    "Его ACPL": float(parts[6]),
                })
            except ValueError:
                continue

    if rows:
        df = pd.DataFrame(rows)
        st.dataframe(df, use_container_width=True, hide_index=True)

        st.divider()
        st.subheader("🔍 Разбор партий против конкретного соперника")
        opponent = st.selectbox("Выбери соперника:", ["—"] + df["Соперник"].tolist())

        if opponent != "—":
            games = query_df_scoped(
                """
                SELECT end_time, white, black, won, draw, reason, url, pgn
                FROM games
                WHERE opp_username = ? AND is_lag=0 AND is_cheater=0 AND {scope}
                ORDER BY end_time DESC
                """,
                (opponent,),
            )

            if games.empty:
                st.info("За выбранный период партий против этого соперника нет.")
            else:
                for _, g in games.iterrows():
                    res = "Победа" if g["won"] else ("Ничья" if g["draw"] else "Поражение")
                    date = pd.to_datetime(g["end_time"], unit="s").strftime("%d.%m.%y")

                    with st.expander(f"{date} | {g['white']} vs {g['black']} | {res} ({g['reason']})"):
                        if st.button("🔬 Открыть в Анализаторе", key=f"ana_{g['url']}"):
                            st.session_state["analyze_pgn"] = g["pgn"]
                            st.session_state["analyze_fen"] = None
                            st.switch_page("pages/6_Analysis.py")
    else:
        st.success("✅ Таких соперников нет!")
else:
    st.info("crushed_by.txt не найден. Запусти 11_psych_opponents.py.")