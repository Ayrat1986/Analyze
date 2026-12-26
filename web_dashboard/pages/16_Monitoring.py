# ============================================================
# web_dashboard/pages/16_Monitoring.py (v26.0, multi-user)
# Date: 2026-12-26
# Изменения:
#  - Убран прямой sqlite3.connect(DB_PATH): идём через utils.db.query_df
#    (работает и с Turso, и с локальной БД).
#  - Фильтр по user_id (monitoring_log после 03b имеет PK (user_id, date)).
#  - st.cache_data(ttl=60) ключуется по (uid,).
# ============================================================
import sys
import os
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st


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

from utils.db import query_df, get_active_user_id, get_active_time_class

st.set_page_config(page_title="Мониторинг", page_icon="📊", layout="wide")
st.title("📊 Мониторинг динамики (Снапшоты)")
st.markdown(
    "Здесь сохраняется история твоих метрик. Каждый запуск `10_psych_rating.py` "
    "создает новую точку на графике."
)

uid = get_active_user_id()
tc = get_active_time_class()
st.caption(f"Активный пользователь: user_id={uid} | time_class={tc}")


@st.cache_data(ttl=60)
def load_monitoring_data(uid_: int):
    """
    Возвращает (df | None, status).
    status: OK / TABLE_NOT_FOUND / EMPTY / ERROR:<msg>
    """
    try:
        df = query_df(
            """
            SELECT date, games, avg_my_rating, avg_opp_rating, perf_rating,
                   acpl, game_r, speed_r, combined_r, delta,
                   stddev_acpl, aggression, hunter_pct, notes
            FROM monitoring_log
            WHERE user_id = ?
            ORDER BY date ASC
            """,
            (int(uid_),),
        )
    except Exception as e:
        msg = str(e).lower()
        if "no such table" in msg:
            return None, "TABLE_NOT_FOUND"
        return None, f"ERROR:{e}"

    if df is None or df.empty:
        return None, "EMPTY"
    return df, "OK"


df, status = load_monitoring_data(uid)

if status == "TABLE_NOT_FOUND":
    st.warning("⚠️ Таблица `monitoring_log` не найдена в базе данных.")
    st.info(
        "💡 **Как исправить:** Запусти в терминале `python run.py --steps 3`, "
        "чтобы создать таблицу, затем `python src/10_psych_rating.py` для первого снапшота."
    )
    st.stop()

if status.startswith("ERROR:"):
    st.error(f"⚠️ Ошибка чтения monitoring_log: {status[6:]}")
    st.stop()

if status == "EMPTY":
    st.info(
        "Таблица создана, но пока пуста. Запусти `python src/10_psych_rating.py`, "
        "чтобы сделать первый снапшот."
    )
    st.stop()

# --- Данные есть ---
df['date_str'] = df['date'].astype(str)

if len(df) < 2:
    st.info(
        "📈 Пока сделан только 1 снапшот. Графики линий начнут рисоваться, "
        "когда накопится хотя бы 2 дня."
    )

st.subheader("📈 CombR, GameR, SpeedR")

fig1 = go.Figure()
fig1.add_trace(go.Scatter(x=df['date_str'], y=df['combined_r'], mode='lines+markers',
                          name='CombR (Общий)', line=dict(color='#AB63FA', width=3)))
fig1.add_trace(go.Scatter(x=df['date_str'], y=df['game_r'], mode='lines+markers',
                          name='GameR (Точность)', line=dict(color='#00CC96', width=2)))
fig1.add_trace(go.Scatter(x=df['date_str'], y=df['speed_r'], mode='lines+markers',
                          name='SpeedR (Скорость)', line=dict(color='#EF553B', width=2)))
fig1.update_layout(xaxis_type='category', title="Динамика рейтингов",
                   margin=dict(l=0, r=0, t=30, b=0), hovermode="x unified")
st.plotly_chart(fig1, use_container_width=True)

st.subheader("Δ (Delta): перекос в скорость или точность")
st.caption(
    "Идеал: от -30 до +30. Если столбик красный и высокий — ты медлишь "
    "(риск цейтнота). Если падает вниз — суетишься."
)

df['delta_color'] = df['delta'].apply(lambda x: '#EF553B' if abs(x) > 30 else '#00CC96')

fig2 = go.Figure(data=[
    go.Bar(
        x=df['date_str'],
        y=df['delta'],
        marker_color=df['delta_color'],
        text=df['delta'],
        textposition='auto',
    )
])
fig2.add_hline(y=30, line_dash="dash", line_color="orange",
               annotation_text="Граница цейтнота (+30)")
fig2.add_hline(y=-30, line_dash="dash", line_color="orange",
               annotation_text="Граница суеты (-30)")
fig2.update_layout(xaxis_type='category', title="Δ (GameR - SpeedR)",
                   margin=dict(l=0, r=0, t=30, b=0))
st.plotly_chart(fig2, use_container_width=True)

st.subheader("🎯 Стабильность (StdDev) и Агрессия (Охотник/Защитник)")

col1, col2 = st.columns(2)
with col1:
    fig3 = px.line(df, x='date_str', y='stddev_acpl', markers=True,
                   title="Разброс ACPL (StdDev)",
                   labels={'stddev_acpl': 'StdDev', 'date_str': 'Дата'})
    fig3.add_hline(y=15, line_dash="dash", line_color="red", annotation_text="Цель: 15")
    fig3.update_layout(xaxis_type='category')
    st.plotly_chart(fig3, use_container_width=True)

with col2:
    fig4 = go.Figure()
    fig4.add_trace(go.Bar(x=df['date_str'], y=df['aggression'],
                          name='Агрессия (Hunter Score)', marker_color='#636EFA'))
    fig4.add_trace(go.Scatter(x=df['date_str'], y=df['hunter_pct'],
                              name='Охотник %', mode='lines+markers',
                              line=dict(color='#FFA15A', width=3), yaxis='y2'))

    fig4.add_hline(y=8.0, line_dash="dash", line_color="green",
                   annotation_text="Порог Охотника (8.0)")
    fig4.update_layout(
        xaxis_type='category',
        title="Агрессия и % партий Охотника",
        yaxis=dict(title="Hunter Score"),
        yaxis2=dict(title="% Охотника", overlaying='y', side='right', range=[0, 100]),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
    )
    st.plotly_chart(fig4, use_container_width=True)

st.subheader("📋 История снапшотов")
df_display = df.rename(columns={
    'date': 'Дата', 'games': 'Игр', 'avg_my_rating': 'Ср.Рейт',
    'avg_opp_rating': 'Ср.Соп', 'perf_rating': 'Perf', 'acpl': 'ACPL',
    'combined_r': 'CombR', 'delta': 'Δ', 'stddev_acpl': 'StdDev',
    'aggression': 'Агрессия', 'hunter_pct': 'Охотник %', 'notes': 'Заметка',
})

df_display['Дата'] = pd.to_datetime(df_display['Дата']).dt.strftime('%Y-%m-%d')

cols = ['Дата', 'Игр', 'Ср.Рейт', 'Ср.Соп', 'Perf', 'ACPL',
        'CombR', 'Δ', 'StdDev', 'Агрессия', 'Охотник %', 'Заметка']
cols = [c for c in cols if c in df_display.columns]
st.dataframe(df_display[cols], use_container_width=True, hide_index=True)