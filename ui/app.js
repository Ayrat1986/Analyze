// ui/app.js — SPA Controller, PyWebView IPC, Chart.js & Multi-Move cm-chessboard Trainer
import { Chessboard, FEN, COLOR, INPUT_EVENT_TYPE } from "./vendor/cm-chessboard/Chessboard.js";
import { Arrows, ARROW_TYPE } from "./vendor/cm-chessboard/extensions/arrows/Arrows.js";
import { Markers, MARKER_TYPE } from "./vendor/cm-chessboard/extensions/markers/Markers.js";

const EXPECTED_SCHEMA = 1;
const START_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1";
const MIN_USER_MOVES = 3;

const WIN_LABELS = {
  "1d": "1 день",
  "7d": "7 дней",
  "30d": "30 дней",
  "90d": "90 дней",
  "365d": "Вся история",
};

const PATTERN_LABELS = {
  blunder: "Грубый зевок (тактика)",
  positional: "Позиционная ошибка",
  lost_piece: "Потеря фигуры",
  lost_queen: "Зевок ферзя",
  allowed_opponent_mate: "Пропущенный мат соперника",
  missed_own_mate: "Упущенный свой мат",
  time_trouble: "Цейтнотная ошибка",
  endgame: "Ошибка в эндшпиле",
};

function labelPattern(tag) {
  if (!tag) return "Грубый зевок";
  return PATTERN_LABELS[tag] || tag.replace(/_/g, " ");
}

function normalizeUciWithChess(fen, moveStr) {
  if (!moveStr) return "";
  const trimmed = String(moveStr).trim();
  if (/^[a-h][1-8][a-h][1-8][qrbnQRBN]?$/.test(trimmed)) {
    return trimmed.toLowerCase();
  }
  if (window.Chess && fen) {
    try {
      const c = new window.Chess(fen);
      const mv = c.move(trimmed);
      if (mv) return `${mv.from}${mv.to}${mv.promotion || ""}`;
    } catch (_) {}
  }
  return trimmed;
}

const state = {
  activeTab: "overview",
  activeWindow: "1d",
  windowsCache: {},
  globals: {},
  dailyDeck: [],
  deck: [],
  deckFilterLabel: null,
  taskIdx: 0,
  trainerMode: "B",
  taskStartMs: 0,
  timerHandle: null,
  replyTimeout: null,
  currentFen: START_FEN,
  expectedBestUci: "",
  stepNum: 1,
  solvedLine: [],
  busyChecking: false,
  soundEnabled: true,
  compactMode: false,
  sessionDirty: false,
  charts: {},
  board: null,
  chess: null,
};

// --- ЗВУК ---
const soundFiles = {
  move: new Audio("vendor/sound/Move.mp3"),
  capture: new Audio("vendor/sound/Capture.mp3"),
  success: new Audio("vendor/sound/GenericNotify.mp3"),
  error: new Audio("vendor/sound/Error.mp3"),
};

function playSound(name) {
  if (!state.soundEnabled) return;
  const audio = soundFiles[name];
  if (audio) {
    audio.currentTime = 0;
    audio.play().catch(() => playBeepFallback(name));
  } else {
    playBeepFallback(name);
  }
}

function playBeepFallback(name) {
  try {
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.frequency.value = name === "success" ? 660 : name === "error" ? 190 : 340;
    gain.gain.value = 0.06;
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start();
    osc.stop(ctx.currentTime + 0.09);
  } catch (_) {}
}

// --- API МОСТ ---
function api() {
  return window.pywebview && window.pywebview.api ? window.pywebview.api : null;
}

function switchTab(tabName) {
  state.activeTab = tabName;
  document.querySelectorAll(".nav-btn[data-tab]").forEach((b) => {
    b.classList.toggle("active", b.dataset.tab === tabName);
  });
  document.querySelectorAll(".tab-view").forEach((v) => {
    v.classList.toggle("active", v.id === `view-${tabName}`);
  });
}

async function bootstrap() {
  if (!api()) {
    setTimeout(bootstrap, 80);
    return;
  }

  initBoard();
  bindEvents();

  const [windowsMap, coach, openings, progress, deck] = await Promise.all([
    api().get_all_windows(),
    api().get_global("coach"),
    api().get_global("openings"),
    api().get_global("progress"),
    api().get_trainer_deck(),
  ]);

  state.windowsCache = windowsMap || {};
  state.globals = {
    coach: coach?.data || {},
    openings: openings?.data || [],
    progress: progress?.data || { blocks: [] },
  };
  state.dailyDeck = (deck || []).map((t) => ({
    ...t,
    played_uci: normalizeUciWithChess(t.fen, t.played_uci),
    best_uci: normalizeUciWithChess(t.fen, t.best_uci),
  }));
  state.deck = [...state.dailyDeck];

  renderCoachBanner();
  renderProgressChart();
  renderOpeningsTable();
  await selectWindow("1d");
  renderDeckPills();

  if (state.deck.length > 0) {
    loadTask(0);
  } else {
    document.getElementById("trainer-header").textContent = "Колода пуста — выберите тему или нажмите «↻ Обновить»";
    document.getElementById("trainer-feedback").textContent =
      "Выберите дебют или паттерн ошибки для тренировки либо нажмите «↻ Обновить».";
  }
}

// --- ПЕРЕКЛЮЧЕНИЕ ОКОН ---
async function selectWindow(winKey) {
  state.activeWindow = winKey;
  document.querySelectorAll(".seg-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.win === winKey);
  });

  const snap = state.windowsCache[winKey];
  if (snap) {
    if (snap.schema_version && snap.schema_version !== EXPECTED_SCHEMA) {
      document.getElementById("alerts-box").innerHTML =
        `<div class="alert-item danger">Несовпадение версии схемы (${snap.schema_version} ≠ ${EXPECTED_SCHEMA}). Нажмите «Обновить».</div>`;
    } else {
      const kpi = snap.kpi || {};
      const contours = snap.contours || {};
      const band = snap.acpl_band || {};

      document.getElementById("blade-badge").textContent = kpi.blade || "⚔️ Форма";
      document.getElementById("meta-stamp").textContent = `Срез: ${snap.built_at || ""}`;
      document.getElementById("kpi-rating").textContent = kpi.rating ?? "—";
      document.getElementById("kpi-home").textContent = `Дом: ${kpi.home_rating ?? "—"}`;
      document.getElementById("kpi-combr").textContent = kpi.combr ?? "—";
      document.getElementById("kpi-window-label").textContent = snap.window_label || winKey;
      document.getElementById("kpi-perf").textContent = kpi.perf ?? "—";
      document.getElementById("kpi-acpl").textContent = kpi.acpl_median ?? "—";
      document.getElementById("kpi-std").textContent = `StdDev: ${band.std ?? "—"}`;

      const delta = Number(kpi.delta || 0);
      const deltaEl = document.getElementById("kpi-delta");
      deltaEl.textContent = `${delta > 0 ? "+" : ""}${delta}`;
      deltaEl.className = "kpi-value " + (Math.abs(delta) <= 20 ? "c-green" : Math.abs(delta) <= 60 ? "c-amber" : "c-red");

      const alertsHtml = (snap.alerts || [])
        .map((a) => `<div class="alert-item ${a.level}">${a.text}</div>`)
        .join("");
      document.getElementById("alerts-box").innerHTML = alertsHtml;

      const p10 = Number(band.p10 || 20);
      const p50 = Number(band.p50 || 40);
      const p90 = Number(band.p90 || 90);
      const leftPct = Math.min(85, Math.max(2, (p10 / 120) * 100));
      const rightPct = Math.min(92, Math.max(5, 100 - (p90 / 120) * 100));
      const medPct = Math.min(95, Math.max(5, (p50 / 120) * 100));
      document.getElementById("band-fill").style.left = `${leftPct}%`;
      document.getElementById("band-fill").style.right = `${rightPct}%`;
      document.getElementById("band-median").style.left = `${medPct}%`;
      document.getElementById("acpl-band-text").textContent = `P10: ${p10} | P50: ${p50} | P90: ${p90}`;

      document.getElementById("contour-diffs").textContent =
        `ΔGS: ${contours.d_gs ?? 0} | ΔAS: ${contours.d_as ?? 0}`;
      updateRadarChart([
        contours.game_r || 2500,
        contours.speed_r || 2500,
        contours.aggr_r || 2500,
        contours.state_r || 2500,
      ]);

      renderMiddlegame(snap.middlegame || {});
      renderPsychology(snap.psychology || {});
      renderTime(snap.time || {}, snap.n_games || 0, snap.middlegame || {});
    }
  }

  // Синхронизируем вкладки «Соперники» и «Разбор» с выбранным окном
  if (api()) {
    const [oppRes, gamesRes] = await Promise.all([
      api().get_opponents_by_window(winKey),
      api().get_recent_games(winKey, 80),
    ]);
    renderOpponentsTable(oppRes || { min_games: 3, max_pct: 35, items: [] }, winKey);
    renderRecentGames(gamesRes || [], winKey);
  }
}

// --- ГРАФИКИ ---
function updateRadarChart(values) {
  if (!window.Chart) return;
  const labels = ["Мышление (GameR)", "Интуиция (SpeedR)", "Ощущения (AggrR)", "Чувства (StateR)"];
  if (!state.charts.radar) {
    const ctx = document.getElementById("chart-radar");
    state.charts.radar = new Chart(ctx, {
      type: "radar",
      data: {
        labels,
        datasets: [{
          label: "Контуры",
          data: values,
          backgroundColor: "rgba(98, 153, 36, 0.25)",
          borderColor: "#629924",
          pointBackgroundColor: "#fff",
        }],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { display: false } },
        scales: {
          r: {
            min: 2350,
            max: 2750,
            ticks: { color: "#8b8987", backdropColor: "transparent", stepSize: 100 },
            grid: { color: "#363431" },
            pointLabels: { color: "#bababa", font: { size: 12 } },
          },
        },
      },
    });
  } else {
    state.charts.radar.data.labels = labels;
    state.charts.radar.data.datasets[0].data = values;
    state.charts.radar.update();
  }
}

function renderProgressChart() {
  if (!window.Chart) return;
  const blocks = state.globals.progress?.blocks || [];
  const ctx = document.getElementById("chart-progress");
  state.charts.progress = new Chart(ctx, {
    type: "line",
    data: {
      labels: blocks.map((b) => b.block),
      datasets: [{
        label: "Средний рейтинг блока",
        data: blocks.map((b) => b.avg_rating),
        borderColor: "#26c2a3",
        backgroundColor: "rgba(38, 194, 163, 0.12)",
        tension: 0.25,
        fill: true,
      }],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: { legend: { display: false } },
      scales: {
        x: { ticks: { color: "#8b8987" }, grid: { color: "#2b2926" } },
        y: { ticks: { color: "#8b8987" }, grid: { color: "#2b2926" } },
      },
    },
  });
}

// --- МНОГОХОДОВЫЙ ТРЕНАЖЁР ---
function initBoard() {
  const el = document.getElementById("trainer-board");
  if (!el || !Chessboard) return;
  state.board = new Chessboard(el, {
    position: FEN.start,
    assetsUrl: "./vendor/cm-chessboard/",
    style: { cssClass: "default", showCoordinates: true, borderType: "thin" },
    extensions: [{ class: Arrows }, { class: Markers }],
  });
}

function clearBoardOverlays() {
  if (!state.board) return;
  state.board.removeArrows();
  state.board.removeMarkers();
}

function drawMoveArrow(uci, type) {
  if (!state.board || !uci || uci.length < 4) return;
  const from = uci.slice(0, 2);
  const to = uci.slice(2, 4);
  state.board.addArrow(type, from, to);
}

async function launchFilteredTrainer(eco, side, pattern, filterTitle) {
  if (!api() || !api().get_positions_by_filter) return;
  const rawTasks = await api().get_positions_by_filter(eco || null, side || null, pattern || null, 20);
  const tasks = (rawTasks || []).map((t) => ({
    ...t,
    played_uci: normalizeUciWithChess(t.fen, t.played_uci),
    best_uci: normalizeUciWithChess(t.fen, t.best_uci),
  }));
  if (tasks.length === 0) {
    alert(`По фильтру «${filterTitle}» в базе не найдено позиций с разобранными ходами.`);
    return;
  }
  state.deck = tasks;
  state.deckFilterLabel = filterTitle;
  closeDrawer();
  switchTab("trainer");
  renderDeckPills();
  loadTask(0);
}

function resetToDailyDeck() {
  state.deck = [...state.dailyDeck];
  state.deckFilterLabel = null;
  renderDeckPills();
  if (state.deck.length > 0) loadTask(0);
}

function updateTrainerMeta(task) {
  const stepInfo =
    state.trainerMode === "B"
      ? ` • Ход ${state.stepNum} из ${MIN_USER_MOVES}+`
      : "";
  const lineStr = state.solvedLine.length ? ` • [${state.solvedLine.join(" ")}]` : "";
  document.getElementById("trainer-meta").textContent =
    `${labelPattern(task.pattern_tag)} • потеря ${task.cp_loss} cp${stepInfo}${lineStr}`;
}

function loadTask(idx) {
  if (!state.deck.length) return;
  clearInterval(state.timerHandle);
  clearTimeout(state.replyTimeout);
  state.busyChecking = false;

  state.taskIdx = (idx + state.deck.length) % state.deck.length;
  const task = state.deck[state.taskIdx];

  state.currentFen = task.fen;
  state.expectedBestUci = task.best_uci;
  state.stepNum = 1;
  state.solvedLine = [];

  const prefix = state.deckFilterLabel ? `[${state.deckFilterLabel}] ` : "";
  const slotTxt = task.slot_index ? ` (слот #${task.slot_index})` : "";
  document.getElementById("trainer-header").textContent =
    `${prefix}Позиция ${state.taskIdx + 1} из ${state.deck.length}${slotTxt}`;

  updateTrainerMeta(task);

  const sideColor = task.side === "b" ? COLOR.black : COLOR.white;
  state.chess = window.Chess ? new window.Chess(task.fen) : null;

  clearBoardOverlays();
  state.board.setOrientation(sideColor);
  state.board.setPosition(task.fen, true);

  const evalPct = Math.min(92, Math.max(8, 50 + (task.side === "w" ? 20 : -20)));
  document.getElementById("trainer-eval-fill").style.height = `${evalPct}%`;

  renderDeckPills();
  state.taskStartMs = performance.now();

  if (state.trainerMode === "A") {
    startModeA(task);
  } else {
    startModeB(task);
  }
}

function attachUserBoardInput(task) {
  const sideColor = task.side === "b" ? COLOR.black : COLOR.white;
  state.board.disableMoveInput();
  state.board.enableMoveInput((event) => {
    if (state.busyChecking) return false;
    if (event.type === INPUT_EVENT_TYPE.moveInputStarted) {
      return true;
    }
    if (event.type === INPUT_EVENT_TYPE.validateMoveInput) {
      let uci = `${event.squareFrom}${event.squareTo}`;
      if (state.chess) {
        const piece = state.chess.get(event.squareFrom);
        const isPromo = piece && piece.type === "p" && (event.squareTo[1] === "8" || event.squareTo[1] === "1");
        const moveObj = state.chess.move({
          from: event.squareFrom,
          to: event.squareTo,
          promotion: isPromo ? "q" : undefined,
        });
        if (!moveObj) return false;
        if (isPromo) uci += "q";
      }
      handleModeBMove(task, uci);
      return true;
    }
  }, sideColor);
}

function startModeB(task) {
  document.getElementById("mode-a-controls").style.display = "none";
  document.getElementById("trainer-feedback").className = "alert-item info";
  document.getElementById("trainer-feedback").textContent =
    `Ход ${task.side === "w" ? "белых" : "чёрных"}. Найди сильнейшее продолжение (серия от ${MIN_USER_MOVES} ходов до ясной позиции).`;

  attachUserBoardInput(task);

  state.timerHandle = setInterval(() => {
    const sec = ((performance.now() - state.taskStartMs) / 1000).toFixed(1);
    document.getElementById("trainer-timer").textContent = `${sec}с`;
  }, 100);
}

async function handleModeBMove(task, userUci) {
  state.busyChecking = true;
  state.board.disableMoveInput();
  state.sessionDirty = true;

  const fb = document.getElementById("trainer-feedback");
  fb.className = "alert-item info";
  fb.textContent = "⏳ Проверка хода и расчёт ответа соперника...";

  const res = await api().evaluate_trainer_step(
    state.currentFen,
    userUci,
    state.expectedBestUci,
    state.stepNum,
    MIN_USER_MOVES
  );

  if (res.eval_bar_pct !== undefined) {
    document.getElementById("trainer-eval-fill").style.height = `${res.eval_bar_pct}%`;
  }

  // --- НЕВЕРНЫЙ ХОД ---
  if (!res.is_correct) {
    clearInterval(state.timerHandle);
    state.busyChecking = false;
    const elapsed = Math.round(performance.now() - state.taskStartMs);

    await state.board.setPosition(state.currentFen, true);
    clearBoardOverlays();
    drawMoveArrow(userUci, ARROW_TYPE.danger);
    if (res.best_uci) drawMoveArrow(res.best_uci, ARROW_TYPE.default);

    const bestLabel = res.best_san ? `${res.best_san} (${res.best_uci})` : res.best_uci;
    const pvSuffix = res.pv_line ? ` | Вариант: ${res.pv_line}` : "";

    if (state.stepNum === 1 && userUci === task.played_uci) {
      playSound("error");
      fb.className = "alert-item danger";
      fb.textContent = `❌ Повтор своей ошибки из партии (${res.user_san || userUci})! Сильнее ${bestLabel}${pvSuffix}`;
      task.status = "repeated_blunder";
      await api().save_trainer_result(task.fen, task.best_uci, "B", "repeated_blunder", userUci, elapsed);
    } else {
      playSound("error");
      fb.className = "alert-item warn";
      fb.textContent = `⚠️ На ходе ${state.stepNum} сыграно ${res.user_san || userUci}, но сильнее ${bestLabel}${pvSuffix}`;
      task.status = "failed";
      await api().save_trainer_result(task.fen, task.best_uci, "B", "failed", userUci, elapsed);
    }
    renderDeckPills();
    return;
  }

  // --- ВЕРНЫЙ ХОД ---
  playSound("move");
  clearBoardOverlays();
  drawMoveArrow(userUci, ARROW_TYPE.default);
  state.solvedLine.push(`${state.stepNum}. ${res.user_san || userUci}`);

  if (res.finished || !res.fen_after_opp || !res.opp_uci) {
    clearInterval(state.timerHandle);
    state.busyChecking = false;
    const elapsed = Math.round(performance.now() - state.taskStartMs);

    playSound("success");
    state.board.addMarker(MARKER_TYPE.circle, userUci.slice(2, 4));
    task.status = "solved";
    // Синхронизируем статус в dailyDeck, если задача оттуда
    const dItem = state.dailyDeck.find((d) => d.fen === task.fen);
    if (dItem) dItem.status = "solved";

    updateTrainerMeta(task);
    renderDeckPills();

    const reason = res.finish_reason || `Задача решена за ${state.stepNum} ход(а)!`;
    fb.className = "alert-item info";
    fb.textContent = `✅ ${reason} (${(elapsed / 1000).toFixed(1)} с) • Линия: ${state.solvedLine.join(" ")}`;

    await api().save_trainer_result(task.fen, task.best_uci, "B", "solved", userUci, elapsed);
    return;
  }

  // Ответ соперника
  state.solvedLine.push(`...${res.opp_san || res.opp_uci}`);
  fb.className = "alert-item info";
  fb.textContent = `✅ Точно (${res.user_san || userUci}${res.alt_accepted ? " — равноценный ход" : ""})! Соперник отвечает ${res.opp_san || res.opp_uci}...`;

  state.replyTimeout = setTimeout(async () => {
    playSound("move");
    state.currentFen = res.fen_after_opp;
    state.expectedBestUci = res.next_best_uci || "";
    state.stepNum += 1;

    if (window.Chess) {
      state.chess = new window.Chess(state.currentFen);
    }

    clearBoardOverlays();
    await state.board.setPosition(state.currentFen, true);
    drawMoveArrow(res.opp_uci, ARROW_TYPE.danger);
    updateTrainerMeta(task);

    fb.textContent = `Соперник сыграл ${res.opp_san || res.opp_uci}. Найди ход №${state.stepNum}!`;
    state.busyChecking = false;
    attachUserBoardInput(task);
  }, 420);
}

function startModeA(task) {
  state.board.disableMoveInput();
  document.getElementById("mode-a-controls").style.display = "none";
  const fb = document.getElementById("trainer-feedback");
  fb.className = "alert-item warn";
  fb.textContent = "⚡ 3 секунды: найди угрозу / мотив без хода!";

  let left = 3.0;
  document.getElementById("trainer-timer").textContent = "3.0с";
  state.timerHandle = setInterval(() => {
    left = Math.max(0, left - 0.1);
    document.getElementById("trainer-timer").textContent = `${left.toFixed(1)}с`;
    if (left <= 0) {
      clearInterval(state.timerHandle);
      playSound("move");
      drawMoveArrow(task.best_uci, ARROW_TYPE.default);
      fb.className = "alert-item info";
      fb.textContent = `Ответ: ${task.best_label || task.best_uci} (${labelPattern(task.pattern_tag)}). Оцени себя:`;
      document.getElementById("mode-a-controls").style.display = "flex";
    }
  }, 100);
}

// --- ОСТАЛЬНЫЕ ВКЛАДКИ ---
function renderCoachBanner() {
  const c = state.globals.coach || {};
  document.getElementById("coach-mantra").textContent = c.mantra || "Держи темп и упрощай при +3.0.";
  document.getElementById("coach-rules").innerHTML = (c.rules || []).map((r) => `<li>${r}</li>`).join("");
}

function renderOpeningsTable() {
  const sideFilter = document.getElementById("opening-side-filter").value;
  const rows = (state.globals.openings || []).filter((o) => sideFilter === "all" || o.side === sideFilter);
  document.getElementById("openings-tbody").innerHTML = rows
    .map(
      (o) => `<tr class="clickable" data-eco="${o.eco}" data-side="${o.side}" data-name="${(o.name || "").replace(/"/g, "&quot;")}" data-games="${o.games}" data-score="${o.score_pct}" data-acpl="${o.avg_acpl}">
        <td class="mono">${o.eco}</td>
        <td>${o.name || "—"}</td>
        <td>${o.side === "white" ? "Белые" : o.side === "black" ? "Чёрные" : o.side}</td>
        <td class="num">${o.games}</td>
        <td class="num ${o.score_pct < 42 ? "c-red" : o.score_pct >= 58 ? "c-green" : ""}">${o.score_pct}%</td>
        <td class="num">${o.avg_acpl}</td>
      </tr>`
    )
    .join("");
}

async function openOpeningDrawer(dataset) {
  const { eco, side, name, games, score, acpl } = dataset;
  const sideRu = side === "white" ? "Белые" : side === "black" ? "Чёрные" : side;
  openDrawer(`${eco} • ${sideRu}`);

  const body = document.getElementById("drawer-body");
  body.innerHTML = `
    <div style="margin-bottom:14px; color:#fff; font-weight:600;">${name || eco}</div>
    <div class="grid-3" style="margin-bottom:14px;">
      <div class="kpi-card"><div class="kpi-label">Партий</div><div class="kpi-value" style="font-size:20px;">${games}</div></div>
      <div class="kpi-card"><div class="kpi-label">Очки</div><div class="kpi-value" style="font-size:20px;">${score}%</div></div>
      <div class="kpi-card"><div class="kpi-label">Ср. ACPL</div><div class="kpi-value" style="font-size:20px;">${acpl}</div></div>
    </div>
    <button class="btn btn-primary" id="btn-train-opening" style="width:100%; margin-bottom:16px; padding:10px;">
      🎯 Отработать позиции из ${eco} в тренажёре
    </button>
    <div class="kpi-label" style="margin-bottom:8px;">Характерные ошибки в этой линии:</div>
    <div id="drawer-opening-positions">Загрузка позиций из базы...</div>
  `;

  document.getElementById("btn-train-opening").onclick = () =>
    launchFilteredTrainer(eco, side, null, `${eco} (${sideRu})`);

  if (api() && api().get_positions_by_filter) {
    const rawList = await api().get_positions_by_filter(eco, side, null, 8);
    const list = (rawList || []).map((t) => ({
      ...t,
      played_uci: normalizeUciWithChess(t.fen, t.played_uci),
      best_uci: normalizeUciWithChess(t.fen, t.best_uci),
    }));
    const listEl = document.getElementById("drawer-opening-positions");
    if (list.length === 0) {
      listEl.innerHTML = `<div class="alert-item info">В базе пока нет сохранённых зевков для ${eco} (${sideRu}).</div>`;
    } else {
      listEl.innerHTML = list
        .map(
          (p, i) => `<div class="alert-item warn" style="margin-bottom:8px; display:flex; justify-content:space-between; align-items:center; gap:8px;">
            <div>
              <div><b>#${i + 1}</b> • ${labelPattern(p.pattern_tag)} (−${p.cp_loss} cp)</div>
              <div class="mono" style="font-size:12px; opacity:0.85;">Ход ${p.played_label || p.played_uci} вместо ${p.best_label || p.best_uci}</div>
            </div>
            <button class="btn" data-open-pos="${i}">На доску →</button>
          </div>`
        )
        .join("");
      listEl.querySelectorAll("button[data-open-pos]").forEach((btn) => {
        btn.onclick = () => {
          const idx = Number(btn.dataset.openPos);
          state.deck = list;
          state.deckFilterLabel = `${eco} (${sideRu})`;
          closeDrawer();
          switchTab("trainer");
          renderDeckPills();
          loadTask(idx);
        };
      });
    }
  }
}

function renderMiddlegame(mg) {
  const buckets = mg.buckets || {};
  const labels = Object.keys(buckets);
  const times = labels.map((k) => Number(buckets[k].avg_time || 0));
  const blunders = labels.map((k) => Number(buckets[k].blunders || 0));

  const bucketRowsHtml = labels
    .map(
      (k) => `<div style="display:flex; justify-content:space-between; padding:6px 0; border-bottom:1px solid var(--border); font-size:13px;">
        <span>Ходы <b>${k}</b>${k === "16-20" ? " (Час X)" : ""}</span>
        <span class="mono"><span class="c-amber">${(buckets[k].avg_time || 0).toFixed(2)} с</span> • <span class="c-red">${buckets[k].blunders || 0} зевков</span></span>
      </div>`
    )
    .join("");

  document.getElementById("mg-summary").innerHTML = `
    <div class="grid-2">
      <div class="kpi-card"><div class="kpi-label">Медиана 1-го зевка</div><div class="kpi-value">${mg.first_blunder_median_move || "—"} ход</div></div>
      <div class="kpi-card"><div class="kpi-label">Слив перевеса +3.0</div><div class="kpi-value c-amber">${mg.sliv_plus3_pct ?? 0}%</div></div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label" style="margin-bottom:6px;">Среднее время на ход и зевки по стадиям</div>
      ${bucketRowsHtml || "<div class='kpi-sub'>Нет данных по времени ходов.</div>"}
    </div>
  `;

  if (!window.Chart) return;
  if (!state.charts.mg) {
    state.charts.mg = new Chart(document.getElementById("chart-middlegame"), {
      type: "bar",
      data: {
        labels,
        datasets: [
          { label: "Ср. время (с)", data: times, backgroundColor: "#e69f00", yAxisID: "y1" },
          { label: "Зевки", data: blunders, backgroundColor: "#cc3333", yAxisID: "y" },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        scales: {
          x: { ticks: { color: "#8b8987" }, grid: { color: "#2b2926" } },
          y: {
            type: "linear",
            position: "left",
            title: { display: true, text: "Зевки", color: "#cc3333" },
            ticks: { color: "#8b8987" },
            grid: { color: "#2b2926" },
          },
          y1: {
            type: "linear",
            position: "right",
            suggestedMax: 8,
            title: { display: true, text: "Ср. время (с)", color: "#e69f00" },
            ticks: { color: "#e69f00" },
            grid: { drawOnChartArea: false },
          },
        },
      },
    });
  } else {
    state.charts.mg.data.labels = labels;
    state.charts.mg.data.datasets[0].data = times;
    state.charts.mg.data.datasets[1].data = blunders;
    state.charts.mg.update();
  }
}

function renderPsychology(psych) {
  const patterns = psych.patterns || {};
  const rawKeys = Object.keys(patterns);
  const ruLabels = rawKeys.map((k) => labelPattern(k));
  const counts = Object.values(patterns);
  const total = counts.reduce((acc, v) => acc + Number(v || 0), 0);

  const patternItemsHtml = rawKeys
    .map((key) => {
      const cnt = Number(patterns[key] || 0);
      const pct = total > 0 ? Math.round((100 * cnt) / total) : 0;
      const titleRu = labelPattern(key);
      return `<div style="display:flex; justify-content:space-between; align-items:center; gap:10px; padding:8px 10px; background:var(--bg); border:1px solid var(--border); border-radius:6px;">
        <div>
          <div style="color:#fff; font-weight:500;">${titleRu}</div>
          <div class="kpi-sub">${cnt} ошибок (${pct}%)</div>
        </div>
        <button class="btn btn-primary" data-train-pattern="${key}" data-pattern-title="${titleRu}">🎯 Тренировать</button>
      </div>`;
    })
    .join("");

  const box = document.getElementById("psych-summary");
  box.innerHTML = `
    <div class="kpi-card"><div class="kpi-label">Первый зевок (медиана)</div><div class="kpi-value">${psych.first_blunder_move || "—"} ход</div></div>
    <div style="display:flex; flex-direction:column; gap:8px;">
      ${patternItemsHtml || "<div class='kpi-sub'>В выбранном периоде ошибок по паттернам не зафиксировано.</div>"}
    </div>
  `;

  box.querySelectorAll("button[data-train-pattern]").forEach((btn) => {
    btn.onclick = () =>
      launchFilteredTrainer(null, null, btn.dataset.trainPattern, btn.dataset.patternTitle);
  });

  if (!window.Chart) return;
  if (!state.charts.patterns) {
    state.charts.patterns = new Chart(document.getElementById("chart-patterns"), {
      type: "doughnut",
      data: {
        labels: ruLabels,
        datasets: [{ data: counts, backgroundColor: ["#cc3333", "#e69f00", "#26c2a3", "#629924", "#8b8987", "#9b59b6"] }],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { labels: { color: "#bababa" } } },
      },
    });
  } else {
    state.charts.patterns.data.labels = ruLabels;
    state.charts.patterns.data.datasets[0].data = counts;
    state.charts.patterns.update();
  }
}

function renderTime(t, nGames, mg) {
  const buckets = mg?.buckets || {};
  const allTimes = Object.values(buckets)
    .map((b) => Number(b.avg_time || 0))
    .filter((v) => v > 0);
  const avgMoveSec =
    t.avg_move_time !== undefined && Number(t.avg_move_time) > 0
      ? t.avg_move_time
      : allTimes.length
      ? (allTimes.reduce((a, b) => a + b, 0) / allTimes.length).toFixed(2)
      : "—";

  const stageCards = Object.keys(buckets)
    .map(
      (k) => `<div class="kpi-card">
        <div class="kpi-label">Ходы ${k}</div>
        <div class="kpi-value c-amber">${(buckets[k].avg_time || 0).toFixed(2)} с</div>
        <div class="kpi-sub">Зевков на отрезке: ${buckets[k].blunders || 0}</div>
      </div>`
    )
    .join("");

  document.getElementById("time-summary").innerHTML = `
    <div class="kpi-card">
      <div class="kpi-label">Просрочки времени</div>
      <div class="kpi-value c-red">${t.timeout_pct ?? 0}%</div>
      <div class="kpi-sub">${t.timeout_count ?? 0} из ${nGames} партий</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">Среднее время на ход (миттельшпиль)</div>
      <div class="kpi-value c-cyan">${avgMoveSec} с</div>
      <div class="kpi-sub">По ходам с 11 по 30</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">Ошибки в цейтноте (&lt; 10 с)</div>
      <div class="kpi-value">${t.low_time_blunders ?? 0}</div>
      <div class="kpi-sub">Зевков при дефиците времени</div>
    </div>
    ${stageCards}
  `;
}

// --- СОПЕРНИКИ ПО ОКНАМ + ПРОСМОТР ПАРТИЙ ---
function renderOpponentsTable(oppData, winKey) {
  const list = oppData.items || [];
  const winTitle = WIN_LABELS[winKey] || winKey;
  const tbody = document.getElementById("opponents-tbody");
  const panelTitle = tbody.closest(".panel")?.querySelector(".panel-title");
  if (panelTitle) {
    panelTitle.textContent = `НЕУДОБНЫЕ СОПЕРНИКИ ЗА ${winTitle.toUpperCase()} (SCORE ≤ ${oppData.max_pct}%, N ≥ ${oppData.min_games})`;
  }

  if (!list.length) {
    tbody.innerHTML =
      `<tr><td colspan="4" class="kpi-sub">За период «${winTitle}» неудобных соперников (N ≥ ${oppData.min_games}, ≤ ${oppData.max_pct}%) не найдено.</td></tr>`;
    return;
  }

  tbody.innerHTML = list
    .map(
      (o) => `<tr class="clickable" data-opp="${o.opponent.replace(/"/g, "&quot;")}">
        <td><b>${o.opponent}</b> <span class="kpi-sub">(${o.wins}W / ${o.draws}D / ${o.losses}L)</span></td>
        <td class="num">${o.games}</td>
        <td class="num c-red">${o.score_pct}%</td>
        <td class="num">${o.avg_acpl}</td>
      </tr>`
    )
    .join("");
}

async function openOpponentDrawer(oppName) {
  const winTitle = WIN_LABELS[state.activeWindow] || state.activeWindow;
  openDrawer(`Соперник: ${oppName} (${winTitle})`);

  const body = document.getElementById("drawer-body");
  body.innerHTML = `<div class="kpi-sub">Загрузка партий против ${oppName}...</div>`;

  const data = await api().get_opponent_games(oppName, state.activeWindow);
  const games = data.games || [];

  body.innerHTML = `
    <div class="grid-3" style="margin-bottom:14px;">
      <div class="kpi-card"><div class="kpi-label">Партий</div><div class="kpi-value" style="font-size:20px;">${data.total}</div></div>
      <div class="kpi-card"><div class="kpi-label">Счёт</div><div class="kpi-value" style="font-size:18px;">+${data.wins} =${data.draws} −${data.losses}</div></div>
      <div class="kpi-card"><div class="kpi-label">Очки %</div><div class="kpi-value c-red" style="font-size:20px;">${data.score_pct}%</div></div>
    </div>
    <div class="kpi-label" style="margin-bottom:8px;">Партии за период «${winTitle}» (нажмите для разбора ошибок):</div>
    <div id="opp-games-list">
      ${games
        .map(
          (g) => `<div class="alert-item ${g.score_num === 0 ? "danger" : g.score_num === 1 ? "info" : "warn"}" style="margin-bottom:8px; display:flex; justify-content:space-between; align-items:center; gap:8px;">
            <div>
              <div><b>${g.date_str}</b> • ${g.my_color === "white" ? "Белые" : g.my_color === "black" ? "Чёрные" : ""} • Результат: <b>${g.my_score}</b></div>
              <div class="mono" style="font-size:12px; opacity:0.85;">Рейтинг: ${g.opp_rating} • ACPL: ${g.acpl} • Зевков: ${g.blunders_count ?? 0}</div>
            </div>
            ${g.url ? `<button class="btn" data-inspect-game="${g.url}">Разбор →</button>` : ""}
          </div>`
        )
        .join("")}
    </div>
  `;

  body.querySelectorAll("button[data-inspect-game]").forEach((btn) => {
    btn.onclick = async () => {
      const url = btn.dataset.inspectGame;
      closeDrawer();
      switchTab("review");
      await loadGameReviewDetails(url);
    };
  });
}

// --- РАЗБОР ПАРТИЙ ПО ОКНАМ ---
function renderRecentGames(games, winKey) {
  const winTitle = WIN_LABELS[winKey] || winKey;
  const tbody = document.getElementById("recent-games-tbody");
  const panelTitle = tbody.closest(".panel")?.querySelector(".panel-title");
  if (panelTitle) {
    panelTitle.textContent = `ПАРТИИ ЗА ${winTitle.toUpperCase()} (${games.length})`;
  }

  if (!games.length) {
    tbody.innerHTML = `<tr><td colspan="4" class="kpi-sub">За период «${winTitle}» партий в базе нет.</td></tr>`;
    return;
  }

  tbody.innerHTML = games
    .map(
      (g) => `<tr class="clickable" data-url="${g.url || g.game_url || ""}">
        <td>${g.opponent || "Соперник"} <span class="kpi-sub">(${g.date_str || ""})</span></td>
        <td class="num">${g.opp_rating || "—"}</td>
        <td class="num ${g.my_score === "1" ? "c-green" : g.my_score === "0" ? "c-red" : ""}">${g.my_score ?? "—"}</td>
        <td class="num">${g.acpl ?? "—"}</td>
      </tr>`
    )
    .join("");
}

async function loadGameReviewDetails(gameUrl) {
  const rev = await api().get_game_review(gameUrl);
  const gInfo = rev.game || {};
  const oppHeader = gInfo.opponent ? `против ${gInfo.opponent} (${gInfo.date_str || ""})` : gameUrl;
  document.getElementById("review-title").textContent = `Партия ${oppHeader}`;

  const blunders = (rev.blunders || []).map((b) => ({
    ...b,
    played_uci: normalizeUciWithChess(b.fen, b.played_uci),
    best_uci: normalizeUciWithChess(b.fen, b.best_uci),
  }));
  const container = document.getElementById("review-blunders");
  container.innerHTML =
    blunders
      .map(
        (b, idx) => `<div class="alert-item danger" style="margin-bottom:8px; display:flex; justify-content:space-between; align-items:center; gap:8px;">
          <div>Ход ${b.ply || "?"}: сыграно <b>${b.played_label || b.played_uci || "?"}</b> вместо <b>${b.best_label || b.best_uci || "?"}</b> (${labelPattern(b.pattern_tag)})</div>
          ${b.fen ? `<button class="btn" data-rev-idx="${idx}">На доску →</button>` : ""}
        </div>`
      )
      .join("") || "<div class='alert-item info'>Крупных зевков в базе по этой партии не зафиксировано.</div>";

  container.querySelectorAll("button[data-rev-idx]").forEach((btn) => {
    btn.onclick = () => {
      const idx = Number(btn.dataset.revIdx);
      const validList = blunders.filter((x) => x.fen && x.best_uci);
      if (!validList.length) return;
      state.deck = validList;
      state.deckFilterLabel = "Разбор партии";
      switchTab("trainer");
      renderDeckPills();
      loadTask(Math.min(idx, validList.length - 1));
    };
  });
}

function renderDeckPills() {
  const pillsHtml = state.deck
    .map(
      (t, i) => `<button class="deck-pill ${i === state.taskIdx ? "active" : ""} ${t.status || ""}" data-idx="${i}">${i + 1}</button>`
    )
    .join("");
  const resetBtn = state.deckFilterLabel
    ? `<button class="btn" id="btn-reset-deck" style="margin-left:6px;">↩ Колода дня (${state.dailyDeck.length})</button>`
    : "";
  const container = document.getElementById("deck-pills");
  container.innerHTML = pillsHtml + resetBtn;
  const rBtn = document.getElementById("btn-reset-deck");
  if (rBtn) rBtn.onclick = resetToDailyDeck;
}

// --- СОБЫТИЯ И ГОРЯЧИЕ КЛАВИШИ ---
function bindEvents() {
  document.querySelectorAll(".nav-btn[data-tab]").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  document.querySelectorAll(".seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => selectWindow(btn.dataset.win));
  });

  document.getElementById("btn-compact").addEventListener("click", async () => {
    state.compactMode = !state.compactMode;
    document.body.classList.toggle("compact-mode", state.compactMode);
    await api().set_compact_mode(state.compactMode);
  });

  document.getElementById("btn-sound").addEventListener("click", () => {
    state.soundEnabled = !state.soundEnabled;
    document.getElementById("sound-label").textContent = state.soundEnabled ? "Звук: ВКЛ" : "Звук: ВЫКЛ";
  });

  document.getElementById("btn-refresh").addEventListener("click", async (e) => {
    e.target.disabled = true;
    e.target.textContent = "⏳ Расчёт...";
    const res = await api().run_pipeline_async();
    if (!res.started) {
      e.target.disabled = false;
      e.target.textContent = "↻ Обновить";
      alert(res.error || "Не удалось запустить пайплайн");
    }
  });

  window.onPipelineFinished = async (res) => {
    const btn = document.getElementById("btn-refresh");
    btn.disabled = false;
    btn.textContent = "↻ Обновить";
    if (res.ok) {
      state.windowsCache = await api().get_all_windows();
      const rawDeck = (await api().get_trainer_deck()) || [];
      state.dailyDeck = rawDeck.map((t) => ({
        ...t,
        played_uci: normalizeUciWithChess(t.fen, t.played_uci),
        best_uci: normalizeUciWithChess(t.fen, t.best_uci),
      }));
      if (!state.deckFilterLabel) {
        state.deck = [...state.dailyDeck];
        renderDeckPills();
        if (state.deck.length > 0) loadTask(0);
      }
      await selectWindow(state.activeWindow);
      playSound("success");
    } else {
      alert("Ошибка пайплайна:\n" + res.log);
    }
  };

  // Тренажёр
  document.getElementById("btn-mode-a").addEventListener("click", () => {
    state.trainerMode = "A";
    loadTask(state.taskIdx);
  });
  document.getElementById("btn-mode-b").addEventListener("click", () => {
    state.trainerMode = "B";
    loadTask(state.taskIdx);
  });
  document.getElementById("btn-flip").addEventListener("click", () => {
    if (state.board) state.board.setOrientation(state.board.getOrientation() === COLOR.white ? COLOR.black : COLOR.white);
  });
  document.getElementById("btn-hint").addEventListener("click", () => {
    const hintMove = state.expectedBestUci || state.deck[state.taskIdx]?.best_uci;
    if (hintMove && state.board) {
      state.board.addMarker(MARKER_TYPE.frame, hintMove.slice(0, 2));
    }
  });
  document.getElementById("btn-sf").addEventListener("click", async () => {
    const fen = state.currentFen || state.deck[state.taskIdx]?.fen || START_FEN;
    const fb = document.getElementById("trainer-feedback");
    fb.className = "alert-item info";
    fb.textContent = "⚙️ Stockfish считает (глубина 18)...";
    const res = await api().analyze_position(fen, 18);
    if (res.ok) {
      const moveLabel = res.best_san ? `${res.best_san} (${res.best_uci})` : res.best_uci;
      const pvSuffix = res.pv_line ? ` • Линия: ${res.pv_line}` : "";
      fb.textContent = `Stockfish: ${moveLabel} • Оценка: ${res.eval_text}${pvSuffix}`;
      if (res.eval_bar_pct !== undefined) {
        document.getElementById("trainer-eval-fill").style.height = `${res.eval_bar_pct}%`;
      }
      clearBoardOverlays();
      drawMoveArrow(res.best_uci, ARROW_TYPE.default);
    } else {
      fb.className = "alert-item danger";
      fb.textContent = `Ошибка Stockfish: ${res.error}`;
    }
  });
  document.getElementById("btn-prev-task").addEventListener("click", () => loadTask(state.taskIdx - 1));
  document.getElementById("btn-next-task").addEventListener("click", () => loadTask(state.taskIdx + 1));

  document.getElementById("deck-pills").addEventListener("click", (e) => {
    if (e.target.dataset.idx !== undefined) loadTask(Number(e.target.dataset.idx));
  });

  document.querySelectorAll("#mode-a-controls button").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const t = state.deck[state.taskIdx];
      const status = btn.dataset.rate;
      const elapsed = Math.round(performance.now() - state.taskStartMs);
      t.status = status;
      const dItem = state.dailyDeck.find((d) => d.fen === t.fen);
      if (dItem) dItem.status = status;
      state.sessionDirty = true;
      await api().save_trainer_result(t.fen, t.best_uci, "A", status, null, elapsed);
      loadTask(state.taskIdx + 1);
    });
  });

  document.getElementById("opening-side-filter").addEventListener("change", renderOpeningsTable);

  document.getElementById("openings-tbody").addEventListener("click", (e) => {
    const tr = e.target.closest("tr");
    if (!tr || !tr.dataset.eco) return;
    openOpeningDrawer(tr.dataset);
  });

  document.getElementById("opponents-tbody").addEventListener("click", (e) => {
    const tr = e.target.closest("tr");
    if (!tr || !tr.dataset.opp) return;
    openOpponentDrawer(tr.dataset.opp);
  });

  document.getElementById("recent-games-tbody").addEventListener("click", async (e) => {
    const tr = e.target.closest("tr");
    if (!tr || !tr.dataset.url) return;
    await loadGameReviewDetails(tr.dataset.url);
  });

  document.getElementById("drawer-close").addEventListener("click", closeDrawer);
  document.getElementById("drawer-backdrop").addEventListener("click", closeDrawer);

  // Горячие клавиши
  document.addEventListener("keydown", (e) => {
    if (["INPUT", "SELECT", "TEXTAREA"].includes(document.activeElement.tagName)) return;
    if (e.code === "Space" && state.activeTab === "trainer") {
      e.preventDefault();
      loadTask(state.taskIdx + 1);
    } else if (["Digit1", "Digit2", "Digit3", "Digit4", "Digit5"].includes(e.code)) {
      const keys = ["1d", "7d", "30d", "90d", "365d"];
      selectWindow(keys[Number(e.code.replace("Digit", "")) - 1]);
    } else if (e.code === "KeyF" && state.activeTab === "trainer") {
      document.getElementById("btn-flip").click();
    } else if (e.code === "KeyH" && state.activeTab === "trainer") {
      document.getElementById("btn-hint").click();
    }
  });

  window.addEventListener("beforeunload", (e) => {
    if (state.sessionDirty) {
      e.preventDefault();
      e.returnValue = "";
    }
  });
}

function openDrawer(title) {
  document.getElementById("drawer-title").textContent = title || "Детали";
  document.getElementById("detail-drawer").classList.add("open");
  document.getElementById("drawer-backdrop").classList.add("open");
}

function closeDrawer() {
  document.getElementById("detail-drawer").classList.remove("open");
  document.getElementById("drawer-backdrop").classList.remove("open");
}

window.addEventListener("DOMContentLoaded", bootstrap);