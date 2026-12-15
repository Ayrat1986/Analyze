================================================================
 CHESS ANALYTICS PROJECT — README
 Версия: v30.1 (GitHub Actions + Turso + Analyze_Android)
 Обновлён: 2026-12-11
================================================================

🌐 ССЫЛКИ НА ПРОЕКТ:
  • GitHub Repository: https://github.com/Ayrat1986/Analyze
  • Streamlit Dashboard: https://analyze-9xd3ohlvpzsie2mxuyvpmz.streamlit.app/
  • Turso App: https://app.turso.tech/ayrat1986
  • Android Client (локально на ПК): Analyze_Android (com.ayrat.chessanalytics)

ЦЕЛЬ ПРОЕКТА:
  Анализ партий chess.com для игрока ~2500-2600 в bullet (1+0).
  Конечная цель игрока: 3000 рейтинга Chess.com.
  Проект = инструмент анализа и автономного тренинга, а не игра за игрока.

ТЕКУЩАЯ СИТУАЦИЯ (Декабрь 2026):
  Баланс точности и скорости ΔGS вернулся в идеальный коридор (+1 на 90д),
  ΔAS = +2, CombR калиброван к Дому (Δ = −9 на 90д, −1 на 365д).
  Текущий рейтинг = 2558 (Дом 90д = 2541, Пик = 2676).
  Внедрён контроль непрерывной игровой сессии (< 30 мин между партиями)
  и светофор лагов «🔴 СТОП-ИГРА» (>= 5.5 с средний лаг / >= 4.5 с пик хода).
  Главная задача — убрать сливы при перевесе +3.0 (34.8%) и просрочки времени (27.4%).

ИГРОК:
  • Играет ТОЛЬКО на телефоне (Samsung Galaxy S24 FE, Android).
  • ОСНОВНОЙ КОНТРОЛЬ: 1+0 (bullet). База времени = 60 сек.
  • Стиль: быстрый интуит, сильный дебют, просадка темпа в миттельшпиле (16–25 ходы).
  • Главная слабость: слив перевеса +3.0 (34.8%), каскадный тильт (69.3%),
    аллергия на агрессию (22.0%), сетевые лаги (34.6% партий).

================================================================
 ОБЛАЧНАЯ И МОБИЛЬНАЯ ИНФРАСТРУКТУРА (v30.1)
================================================================
  1. GitHub Repository: Ayrat1986/Analyze (хранение кода, отчётов и data/chess.db).
  2. GitHub Actions: .github/workflows/update.yml.
     Запускает ПОЛНЫЙ цикл (python run.py) на серверах Ubuntu:
     скачивает партии, запускает Stockfish, считает ACPL, обновляет 00_INDEX.txt
     и отчёты, пушит результат в репозиторий.
  3. Turso (libSQL): облачная база данных для веб-дашборда (Streamlit)
     и сохранения прогресса тренировок.
  4. Android-приложение (Analyze_Android): автономный мобильный клиент с нативным
     libstockfish.so, скачивающий data/chess.db с GitHub (с сохранением
     trainer_progress) и пересчитывающий витрины ui_snapshots локально на смартфоне.

================================================================
 АРХИТЕКТУРА (src/)
================================================================
  chess.com API -> data/chess_api_cache.json
       │
       ▼
  data/stockfish_cache.json (Stockfish, ACPL, зевки, PGN, clocks)
       │
       ▼
  data/chess.db (SQLite — основная база для анализа)
       ├──► Turso (облачная libSQL) ──► Streamlit Dashboard (Облако)
       └──► build_ui_data.py (ui_snapshots) ──► Analyze_Android (Телефон)

  ── ЯДРО (src/analysis/) ────────────────────────────────────
    game.py            — доменная модель партии (opp_style, time=30.0)
    engine_pool.py     — пул Stockfish (защита от BrokenPipe)
    cache.py           — кэширование промежуточных результатов
    constants.py       — константы (DEPTH, пороги зевков)
    helpers.py         — доменно-нейтральные утилиты
    common.py          — WAL-режим, WINDOWS, RATING_BUCKETS

  ── КЛЮЧЕВЫЕ МОДУЛИ ────────────────────────────────────────
    analysis/utils/build_cache.py    — Хэши для инкрементальной сборки
    analysis/dashboard_aggression.py — Агрессия (вынесено)
    analysis/dashboard_dynamics.py   — Динамика, снапшоты и сессии (< 30 мин)
    analysis/dashboard_index_ext.py  — Сводки для 00_INDEX.txt (v30.1: лаги сессии,
                                       пик хода, СТОП-ИГРА, дебюты по 4 ходам)
    analysis/dashboard_trends.py     — Тренды и графики
    analysis/coach/                  — Пакет тренера (4 модуля)
    analysis/psych_rating/           — Пакет рейтинга (6 модулей)
    analysis/openings/cheat_sheets.py — Шпаргалки D00, D02, D10
    analysis/opponents/trainer.py    — Тренажер анти-агрессора
    src/_common.py                   — Проверка STOCKFISH_PATH (env)
    .github/workflows/update.yml     — Облачный CI/CD (полный цикл)

  ── СБОРКА ДАШБОРДОВ ────────────────────────────────────────
    analysis/dashboard.py          — оркестратор
    analysis/dashboard_helpers.py  — фасад (SQL и сводки для 00_INDEX)
    analysis/dashboards/           — 9 сборщиков (включая index.py v30.1)

  ── ДОМЕНЫ ──────────────────────────────────────────────────
    openings/       — anatomy, reports, planner, cheat_sheets
    middlegame/     — 6 модулей (advantage_speed, transition, ...)
    psych_focus/    — blunder_anatomy, first_blunder, missed, review
    psych_state/    — time_management, speed_rating, combined_rating
    opponents/      — weakness, trainer
    psych_rating/   — monitoring (снапшоты)

  ── ОРКЕСТРАЦИЯ ─────────────────────────────────────────────
    run.py                — конвейер (--fast, --force, кэш)
    13_dashboard_final.py — тонкий оркестратор

================================================================
 СХЕМА БАЗЫ ДАННЫХ
================================================================
  games (основная таблица официальных партий 1+0):
    url, end_time, white, black, opening, eco, my_rating, opp_rating, 
    opp_username, won, draw, reason, is_lag, is_cheater, acpl, 
    acpl_opening, acpl_middlegame, acpl_endgame, accuracy, 
    critical_moments, max_eval_advantage, min_eval_advantage, 
    momentum_after_blunder, eval_after_opening, opening_line, pgn, 
    clocks, eval_history, time_control, flag_result, my_clock_at_timeout, 
    opp_clock_at_timeout, opp_style

  blunders (зевки):
    game_url, move_num, move_uci, loss_cp, pattern_tag, is_my_blunder, 
    time_spent, next_move_time, fen_before, best_move_uci, missed_threat

  monitoring_log (снапшоты динамики):
    date, games, avg_my_rating, avg_opp_rating, perf_rating, acpl, 
    game_r, speed_r, combined_r, delta, stddev_acpl, aggression, 
    hunter_pct, notes

  checkins (дневник):
    date, sleep_hours, mood, energy, stress, note

  trainer_progress (UI-состояние тренировок):
    task_hash, task_type, fen, status, attempts, last_seen, 
    next_review, created_at

  ui_snapshots (витрины для Android-клиента):
    window_key, payload_json, updated_at

  sparring_games (изолированные тренировочные партии против Stockfish на Android):
    id, played_at, time_control, stockfish_elo, mode, result, pgn,
    acpl, game_r, speed_r, aggr_r, state_r, comb_r

================================================================
 КЛЮЧЕВЫЕ ЦИФРЫ (на 2026-12-11, окно 90 дней)
================================================================
  Партий в окне (90д):      2284 (всего в базе 2911 за 365д; в анализе лагов 2288)
  Средний рейтинг (90д):    2541 (последний: 2558, пик: 2676, дно: 2410)
  ACPL общий:               57.7 CP (медиана P50: 53, P10: 27.8, P90: 90.5)
  ACPL миттельшпиля:        55.8 CP (просадка темпа: 1.59 с/ход; 21–25 ходы: 1.80 с/ход)
  StdDev ACPL:              40.2 (цель < 15)
  Winrate общий:            47.8%
  Скорость:                 1.16 сек/ход
  Каскады в миттельшпиле:   61.8% (всего 69.3% партий с зевками)
  Лаги:                     34.6% партий (Win% без лагов 53.4% vs с лагами 36.9%,
                            средняя потеря в лагающих играх 7.2 с / 2.5 с на все игры)
  Просрочки времени (90д):  27.4% (625 партий; из 628 флагов в сводке лагов — 415 при +3.0)
  
  МЕТРИКИ МОНИТОРИНГА (шкала 3200, веса по 0.25):
  • CombR (90д): 2532 (GameR 2536, SpeedR 2535, AggrR 2529, StateR 2527)
  • Δ (CombR − Дом): −9 (баланс 90д); ΔGS: +1; ΔAS: +2
  • Агрессия: 7.4 (Охотник 36%)

================================================================
 ТОП-3 СЛАБОСТИ (по данным)
================================================================
  1. Провалы в миттельшпиле (ACPL миттельшпиля = 55.8 CP)
     → 02_middlegame.txt / psych_focus/blunder_anatomy.py
     → лечение: на ходах 16–25 микро-пауза 0.2 сек, проверка шахов и коневых вилок.

  2. Слив перевеса (+3.0) (34.8% — 541 из 1553 партий)
     → middlegame/win_loss_conversion.py → 02_middlegame.txt
     → лечение: при +3.0 — держи ритм (не замедляйся в расчёте и не отдавай флаг).

  3. Просрочки времени (27.4% — 625 партий; 415 флагов при +3.0)
     → psych_state/time_management.py → 03_endgame.txt
     → лечение: при <10 сек шахуй и руби флаг; закрывать игру при 🔴 СТОП-ИГРА.

================================================================
 БЫСТРЫЙ СТАРТ
================================================================
  # Внимание: Основной расчет теперь идет в облаке!
  # Локально запускаем только для тестов или ручного разбора.

  # Стянуть свежие данные из облака (утром):
  # GitHub Desktop -> Pull origin (или кнопка обновления в Android-приложении)

  # Полный прогон (CLI)
  python run.py --keep-going

  # Проверить, что будет запущено (без запуска)
  python run.py --dry-run

  # Только конкретные шаги (5=дебюты, 6=миттельшпиль)
  python run.py --steps 5,6

  # Быстрый режим (пропуск тяжелых шагов)
  python run.py --fast

  # Принудительный пересчет (игнорировать кэш)
  python run.py --force

  # Пересборка дашбордов и 00_INDEX.txt
  python 13_dashboard_final.py

  # Запуск веб-дашборда (Streamlit)
  python -m streamlit run web_dashboard/app.py

================================================================
 КАРТА ПРОЕКТА (что где лежит)
================================================================

  ┌─ [DOC] Корневые документы (читать первыми) ────────────────┐
  ├── START_HERE.txt        ← ★ НАЧНИ ЗДЕСЬ (5 шагов, v30.1) ★
  ├── README.txt            ← ВЫ ЗДЕСЬ (v30.1)
  ├── PROJECT_RULES.txt     ← Что НЕ предлагать (v30.1)
  ├── LIMITS.txt            ← Потолок аналитики, путь к 3000 (v30.1)
  ├── CODEX.txt             ← Кодекс Пули (Интерфейс Мастера v1.7)
  ├── 00_INDEX.txt          ← DASHBOARD INDEX (v30.1)
  └────────────────────────────────────────────────────────────┘

  ┌─ [DATA] Данные (не трогать руками) ────────────────────────┐
  ├── data/
  │    ├── chess.db                ← SQLite (games, blunders, ui_snapshots, sparring_games)
  │    ├── chess_api_cache.json    ← Сырые ответы API
  │    ├── stockfish_cache.json    ← Результаты Stockfish
  │    ├── combined_rating_coefs.json ← Коэффициенты CombinedR
  │    ├── codex_rules.json        ← «Кодекс Пули» (JSON)
  │    ├── config.json             ← player, email, stockfish_path
  │    ├── build_cache/            ← Хэши шагов (для run.py)
  │    └── backup/                 ← Бэкапы (5 последних)
  └────────────────────────────────────────────────────────────┘

  ┌─ [CORE] Код анализа (src/) ────────────────────────────────┐
  ├── src/
  │    ├── _common.py
  │    ├── _chess_utils.py
  │    ├── run.py                  ← Оркестратор
  │    ├── update_light.py         ← (Legacy) облегченный апдейт
  │    ├── 00_data_quality.py
  │    ├── 01_fetch_chess_api.py
  │    ├── 02_analyze_stockfish.py
  │    ├── 02a_check_cheaters.py
  │    ├── 03_migrate_sqlite.py    ← WAL + индексы + ON CONFLICT
  │    ├── 04_export_csv.py
  │    ├── 05_openings.py
  │    ├── 06_middlegame.py
  │    ├── 07_endgame.py
  │    ├── 08_psych_focus.py
  │    ├── 09_psych_state.py
  │    ├── 10_psych_rating.py      ← Оркестратор + снапшот
  │    ├── 11_psych_opponents.py   ← Оркестратор
  │    ├── 12_coach.py             ← Оркестратор
  │    ├── 13_dashboard_final.py
  │    │
  │    ├── core/
  │    │    ├── метрики.py         ← game_rating, speed_rating, aggression_rating, state_rating, combined_rating, perf
  │    │    ├── стили.py           ← get_style
  │    │    ├── пороги.py          ← get_threshold
  │    │    └── time_control.py    ← 1+0 / 3+2
  │    │
  │    └── analysis/               ← Пакет анализа
  │         ├── common.py          ← WAL, WINDOWS, RATING_BUCKETS
  │         ├── game.py            ← opp_style, time=30.0
  │         ├── engine_pool.py
  │         ├── cache.py
  │         ├── constants.py
  │         ├── helpers.py
  │         ├── dashboard.py
  │         ├── dashboard_helpers.py ← фасад
  │         ├── dashboard_aggression.py
  │         ├── dashboard_dynamics.py  ← full_dynamics, сессии (<30 мин)
  │         ├── dashboard_index_ext.py ← лаги сессии, пик хода, СТОП-ИГРА
  │         ├── dashboard_trends.py
  │         ├── dashboards/        ← 9 сборщиков (index.py v30.1)
  │         ├── openings/          ← +cheat_sheets
  │         ├── middlegame/
  │         ├── psych_focus/
  │         ├── psych_state/
  │         ├── psych_rating/      ← 6 модулей
  │         ├── coach/             ← 4 модуля
  │         ├── trainer/           ← smart_deck
  │         ├── utils/             ← build_cache
  │         └── opponents/         ← +trainer
  └────────────────────────────────────────────────────────────┘

  ┌─ [REPORT] Отчёты (reports/) ───────────────────────────────┐
  ├── reports/
  │    ├── dashboards/             ← 01..08 (сводки за 5 строк)
  │    ├── reviews/                ← Разборы партий
  │    ├── training/               ← Колода, эндшпиль
  │    └── (txt-отчёты по доменам)
  └────────────────────────────────────────────────────────────┘

  ┌─ [WEB] Веб-интерфейс (web_dashboard/) ─────────────────────┐
  ├── web_dashboard/
  │    ├── app.py                  ← Главная (Overview)
  │    ├── pages/                  ← Страницы Streamlit
  │    │    ├── 1_Overview.py      ← Общий обзор метрик
  │    │    ├── 2_Openings.py      ← Дебюты
  │    │    ├── 3_ACPL.py          ← Точность по фазам
  │    │    ├── 4_Endurance.py     ← Выносливость и тильт
  │    │    ├── 5_Blunders.py      ← Зевки и колода (st.radio)
  │    │    ├── 6_Analysis.py      ← Анализ FEN/PGN
  │    │    ├── 7_Blitz.py         ← Игра против Stockfish
  │    │    ├── 8_Session_Tracker.py ← Микро-сессии
  │    │    ├── 9_Coach.py         ← План тренера
  │    │    ├── 10_Opponents.py    ← Психология соперников
  │    │    ├── 11_Trainer.py      ← Тренажер (тап + drag)
  │    │    ├── 12_Metrics_Trend.py ← Тренды GameR/SpeedR
  │    │    ├── 13_Blunder_Map.py  ← Карта зевков
  │    │    ├── 14_Daily_Rhythm.py ← Суточный ритм и каскады
  │    │    ├── 15_Review.py       ← Разбор партии
  │    │    └── 16_Monitoring.py   ← Графики динамики (снапшоты)
  │    └── utils/
  │         ├── db.py              ← Подключение к Turso (libSQL)
  │         ├── chess_vis.py       ← Отрисовка SVG-доски
  │         ├── engine.py          ← Пул Stockfish (для веба)
  │         └── trainer_db.py      ← Сохранение прогресса
  └────────────────────────────────────────────────────────────┘

================================================================
 ШКАЛА РЕЙТИНГА CHESS.COM И КВАЛИФИКАЦИЙ (v30.1)
================================================================
  ⚠️ ВАЖНО: GameR — это только потенциал точности.
  Реальный рейтинг Chess.com ≈ Perf (Результат).
  Именно рейтинг Chess.com определяет квалификацию.

  2400–2600   КМС                    ← средний рейтинг (2541)
  2600–2800   МФ (мастер ФИДЕ)
  2800–3000   ММ (международный)     ← цель (3000)
  3000–3200   МГ (гроссмейстер)
  3400–3500   Накамура / Карлсен

  Твой средний рейтинг = 2541 (КМС), последний = 2558, пик = 2676.
  Твой P10 GameR = 2881 — это потенциал, но он не равен рейтингу.
  Разрыв = цейтнот при +3.0, тильт, сетевые лаги.

  Цель 3000 = поднять реальный рейтинг, а не GameR.
  Путь: держать ΔGS и ΔAS в ±30, соблюдать стоп-триггер по лагам сессии и убрать слив +3.0.
================================================================