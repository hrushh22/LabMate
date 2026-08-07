// LabMate dashboard -- vanilla JS, no build step, no framework.
//
// Two data sources behind one render pipeline: `loadDemoData()` reads
// static JSON (works on GitHub Pages, no backend); `loadLiveData()`
// calls the local FastAPI backend. Both populate the same `state`
// object, and everything below renders from `state` alone -- the render
// functions never know or care which mode produced the data.

const PredictionBoard = window.LabMatePrediction;
const MiniCharts = window.LabMateMiniCharts;
const escapeHtml = PredictionBoard.escapeHtml;

function safeClassToken(value) {
  return String(value == null ? "unknown" : value)
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, "_")
    .replace(/^_+|_+$/g, "") || "unknown";
}

const state = {
  mode: localStorage.getItem("labmate_mode") || window.LABMATE_CONFIG.mode,
  status: null,
  devices: [],
  benchHealth: [],
  // Bench Health has no history endpoint -- accumulated locally, one point
  // per poll tick, so the mini trend chart has something real to draw
  // (not fabricated). Keyed by bench_id since the focus bench can change.
  healthHistory: {},
  // First-observed wall-clock time per timeline step label, so the
  // redesigned timeline can show honest "3s ago"-style relative time
  // without the backend needing to add per-step timestamps it doesn't have.
  timelineFirstSeen: {},
  // Live mode's sensor endpoints (both /api/sensors/latest and the SSE
  // stream) only ever return the single newest reading per bench, not a
  // history -- accumulated here, same rationale as healthHistory above.
  // Demo mode's static snapshot already contains real multi-point history,
  // so sensorHistoryForBench() uses that directly instead when present.
  sensorHistory: {},
  sensors: [],
  logs: [],
  incidents: [],
  currentIncidentId: null,
  explanation: null,
  rootCause: null,
  responsePlan: null,
  recovery: null,
  feedback: null,
  demoTimeline: null,
  // Sticky and DELIBERATELY separate from currentIncidentId: incidents
  // fire/auto-clear every minute or two in this app, and a chat mid-
  // conversation must never silently jump to a different (empty)
  // incident just because a new one became "current". Once anchored,
  // this only moves if the anchored incident is gone entirely (e.g. a
  // full Reset) or the user explicitly asks to follow the live one.
  chatIncidentId: null,
  chatHistory: [],
  // In-flight camera/upload attachment for the next chat message, and a
  // client-only "analyzing" placeholder shown while /chat_with_vision is
  // pending -- both deliberately separate from chatHistory (backend state)
  // so a slow vision-model response can't be clobbered by the poll loop.
  chatAttachment: null,
  chatPending: null,
  chatUnread: 0,
  lastNotifiedIncidentId: null,
  cameraStream: null,
  prediction: {
    selectedBenchId: "B3",
    selectedTestRunId: null,
    windowMinutes: 15,
    envelope: { state: "collecting", bench_id: "B3", test_run: null, prediction: null, available_test_runs: [] },
    history: [],
    events: [],
    testRuns: [],
    dataMode: "demo",
    lastReceivedAt: null,
    lastOrderKey: null,
    streamConnected: false,
    streamFailed: false,
    error: null,
    renderedState: null,
    chartModel: null,
    inspectedPointIndex: null,
  },
};

let pollHandle = null;
let predictionResizeHandle = null;

// -- fetch helpers ----------------------------------------------------------

function apiUrl(path) {
  return `${window.LABMATE_CONFIG.apiBaseUrl}${path}`;
}

function demoUrl(file) {
  return `${window.LABMATE_CONFIG.demoDataPath}/${file}`;
}

async function getJson(url) {
  const res = await fetch(url);
  if (res.status === 404) return null;
  if (!res.ok) throw new Error(`${url} -> HTTP ${res.status}`);
  return res.json();
}

async function postJson(path, body) {
  const res = await fetch(apiUrl(path), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!res.ok) throw new Error(`${path} -> HTTP ${res.status}`);
  return res.json();
}

// -- data loading -------------------------------------------------------------

function normalizeTestRuns(payload) {
  if (Array.isArray(payload)) return payload;
  if (payload && Array.isArray(payload.test_runs)) return payload.test_runs;
  if (payload && Array.isArray(payload.available_test_runs)) return payload.available_test_runs;
  return [];
}

function setPredictionEnvelope(payload, options = {}) {
  const predictionState = state.prediction;
  const envelope = payload && typeof payload === "object" ? payload : {};
  predictionState.envelope = {
    state: envelope.state || (envelope.prediction ? "live" : "collecting"),
    bench_id: envelope.bench_id || predictionState.selectedBenchId,
    test_run: envelope.test_run || null,
    prediction: envelope.prediction || null,
    available_test_runs: normalizeTestRuns(envelope.available_test_runs || envelope.test_runs),
    trend: envelope.trend || null,
  };
  const available = normalizeTestRuns(envelope.available_test_runs || envelope.test_runs);
  if (
    Object.prototype.hasOwnProperty.call(envelope, "available_test_runs") ||
    Object.prototype.hasOwnProperty.call(envelope, "test_runs")
  ) {
    predictionState.testRuns = available;
  }
  if (options.received) predictionState.lastReceivedAt = Date.now();
}

function setPredictionHistory(payload, replace = true) {
  const predictionState = state.prediction;
  const history = payload && typeof payload === "object" ? payload : {};
  const points = Array.isArray(payload) ? payload : Array.isArray(history.points) ? history.points : [];
  const events = Array.isArray(history.events) ? history.events : [];
  predictionState.history = replace
    ? PredictionBoard.mergeHistory([], points, window.LABMATE_CONFIG.predictionMaxHistoryPoints)
    : PredictionBoard.mergeHistory(
        predictionState.history,
        points,
        window.LABMATE_CONFIG.predictionMaxHistoryPoints
      );
  if (replace) {
    predictionState.events = events.slice(-window.LABMATE_CONFIG.predictionMaxHistoryPoints);
  } else if (events.length) {
    appendPredictionEvents(events);
  }
}

function appendPredictionEvents(events) {
  const predictionState = state.prediction;
  const merged = new Map();
  [...predictionState.events, ...(Array.isArray(events) ? events : [events])].forEach((event) => {
    if (!event || typeof event !== "object") return;
    const timestamp = PredictionBoard.eventTimestamp(event);
    if (timestamp == null) return;
    const key = event.event_id || `${timestamp}:${event.event_type || event.type || event.label || "event"}`;
    merged.set(String(key), event);
  });
  predictionState.events = [...merged.values()]
    .sort((left, right) => PredictionBoard.eventTimestamp(left) - PredictionBoard.eventTimestamp(right))
    .slice(-window.LABMATE_CONFIG.predictionMaxHistoryPoints);
}

async function loadDemoData() {
  const [
    devices,
    benchHealth,
    sensors,
    logs,
    incidents,
    rootCauses,
    responses,
    recoveries,
    timeline,
    predictionCurrent,
    predictionHistory,
    testRuns,
  ] =
    await Promise.all([
      getJson(demoUrl("device_status.json")),
      getJson(demoUrl("bench_health.json")),
      getJson(demoUrl("sensor_readings.json")),
      getJson(demoUrl("log_events.json")),
      getJson(demoUrl("incidents.json")),
      getJson(demoUrl("root_cause_reports.json")),
      getJson(demoUrl("response_plans.json")),
      getJson(demoUrl("recovery.json")),
      getJson(demoUrl("demo_timeline.json")),
      getJson(demoUrl("prediction_current.json")),
      getJson(demoUrl("prediction_history.json")),
      getJson(demoUrl("test_runs.json")),
    ]);

  state.status = { service: "labmate", status: "ok (demo)", backends: { mode: "demo -- static snapshot, no backend" } };
  state.devices = devices || [];
  state.benchHealth = benchHealth || [];
  state.sensors = sensors || [];
  state.logs = logs || [];
  state.incidents = incidents || [];
  state.currentIncidentId = state.incidents[0] ? state.incidents[0].incident_id : null;
  state.explanation = null; // not part of the static demo_data set
  state.rootCause = (rootCauses && rootCauses[0]) || null;
  state.responsePlan = (responses && responses[0]) || null;
  state.recovery = (recoveries && recoveries[0]) || null;
  state.feedback = null;
  state.demoTimeline = timeline;
  state.chatHistory = []; // chat needs a live backend -- not part of the static demo_data set
  state.prediction.dataMode = "demo";
  if (predictionCurrent && predictionCurrent.bench_id) {
    state.prediction.selectedBenchId = String(predictionCurrent.bench_id);
    state.prediction.selectedTestRunId = null;
  }
  state.prediction.error = predictionCurrent ? null : "Static prediction data is unavailable.";
  state.prediction.streamConnected = false;
  state.prediction.streamFailed = false;
  state.prediction.lastOrderKey = null;
  state.prediction.lastReceivedAt = Date.now();
  setPredictionEnvelope(
    predictionCurrent || {
      state: "error",
      bench_id: state.prediction.selectedBenchId,
      test_run: null,
      prediction: null,
      available_test_runs: [],
    }
  );
  setPredictionHistory(predictionHistory || { points: [], events: [] });
  state.prediction.testRuns = normalizeTestRuns(testRuns).length
    ? normalizeTestRuns(testRuns)
    : normalizeTestRuns(predictionCurrent && predictionCurrent.available_test_runs);
}

async function loadLivePrediction() {
  const predictionState = state.prediction;
  const benchId = predictionState.selectedBenchId || "B3";
  const runSuffix = predictionState.selectedTestRunId
    ? `?test_run_id=${encodeURIComponent(predictionState.selectedTestRunId)}`
    : "";
  const historyParams = new URLSearchParams({ minutes: String(predictionState.windowMinutes) });
  if (predictionState.selectedTestRunId) historyParams.set("test_run_id", predictionState.selectedTestRunId);

  const [current, history] = await Promise.all([
    getJson(apiUrl(`/api/benches/${encodeURIComponent(benchId)}/prediction${runSuffix}`)),
    getJson(apiUrl(`/api/benches/${encodeURIComponent(benchId)}/prediction/history?${historyParams.toString()}`)),
  ]);
  if (!current) throw new Error(`No prediction response for Bench ${benchId}`);

  predictionState.dataMode = "live";
  predictionState.error = null;
  predictionState.streamFailed = false;
  setPredictionEnvelope(current, { received: true });
  setPredictionHistory(history || { points: [], events: [] });
}

async function loadLiveData() {
  const status = await getJson(apiUrl("/api/status"));
  const [devices, benchHealth, sensors, logs, incidents] = await Promise.all([
    getJson(apiUrl("/api/devices/status")),
    getJson(apiUrl("/api/benches/health")),
    getJson(apiUrl("/api/sensors/latest")),
    getJson(apiUrl("/api/logs/latest")),
    getJson(apiUrl("/api/incidents")),
  ]);

  state.status = status;
  state.devices = devices || [];
  state.benchHealth = benchHealth || [];
  state.sensors = sensors || [];
  state.logs = logs || [];
  state.incidents = incidents || [];
  // Prefer the newest incident that's still active (not auto-closed by a
  // recovered reading) -- once a bench goes back to healthy, its old
  // incident shouldn't keep occupying "Current Incident" / the LED state.
  const activeIncident = state.incidents.find((i) => !i.closed);
  state.currentIncidentId = activeIncident ? activeIncident.incident_id : null;

  if (state.currentIncidentId) {
    const id = state.currentIncidentId;
    const [explanation, rootCause, responsePlan, recovery, feedback] = await Promise.all([
      getJson(apiUrl(`/api/incidents/${encodeURIComponent(id)}/explanation`)),
      getJson(apiUrl(`/api/incidents/${encodeURIComponent(id)}/root-cause`)),
      getJson(apiUrl(`/api/incidents/${encodeURIComponent(id)}/response`)),
      getJson(apiUrl(`/api/incidents/${encodeURIComponent(id)}/recovery`)),
      getJson(apiUrl(`/api/incidents/${encodeURIComponent(id)}/feedback`)),
    ]);
    state.explanation = explanation;
    state.rootCause = rootCause;
    state.responsePlan = responsePlan;
    state.recovery = recovery;
    state.feedback = feedback;
  } else {
    state.explanation = state.rootCause = state.responsePlan = state.recovery = state.feedback = null;
  }

  // Chat is intentionally on its OWN incident anchor, not currentIncidentId
  // -- see the state comment. Only re-anchor if nothing's anchored yet, or
  // the anchored incident is gone entirely (e.g. after a full Reset).
  //
  // Falls back to the most recent incident overall (state.incidents is
  // newest-first), not just the currently-open one: incidents on this
  // system are often short-lived (a reading recovers within a poll tick
  // or two), so "only chat about a still-open incident" meant a page
  // load landing between incidents -- extremely common in practice --
  // left chat permanently anchored to nothing until a brand new incident
  // happened to be open at that exact moment. Asking "what just happened"
  // about an incident that closed a minute ago is a completely normal
  // thing to want, so it shouldn't require catching it while still open.
  const knownIds = new Set(state.incidents.map((i) => i.incident_id));
  if (state.chatIncidentId === null || !knownIds.has(state.chatIncidentId)) {
    state.chatIncidentId = state.currentIncidentId || (state.incidents[0] ? state.incidents[0].incident_id : null);
  }
  state.chatHistory = state.chatIncidentId
    ? (await getJson(apiUrl(`/api/incidents/${encodeURIComponent(state.chatIncidentId)}/chat`))) || []
    : [];

  // Prediction is deliberately a panel-local concern: if its API is down,
  // keep every existing live sensor/incident/chat panel intact instead of
  // triggering refreshAll()'s whole-dashboard Demo fallback.
  try {
    await loadLivePrediction();
  } catch (error) {
    console.warn("prediction refresh failed:", error);
    state.prediction.dataMode = "live";
    state.prediction.error = error && error.message ? error.message : "Prediction data is unavailable.";
    if (!state.prediction.envelope.prediction) {
      state.prediction.envelope = {
        state: "error",
        bench_id: state.prediction.selectedBenchId,
        test_run: null,
        prediction: null,
        available_test_runs: [],
      };
    }
  }
}

async function refreshAll() {
  try {
    if (state.mode === "live") {
      await loadLiveData();
      hideBanner();
    } else {
      await loadDemoData();
    }
  } catch (err) {
    if (state.mode === "live") {
      showBanner(`Live backend unreachable (${err.message}) -- showing demo data instead.`, true);
      await loadDemoData();
    } else {
      showBanner(`Failed to load demo data: ${err.message}`, true);
    }
  }
  render();
}

// -- mode + polling -----------------------------------------------------------

let _sseSource = null;
let _predictionSseSource = null;
let _predictionFreshnessHandle = null;

function _handlePredictionStreamEvent(event, explicitType) {
  let parsed;
  try {
    parsed = JSON.parse(event.data);
  } catch (error) {
    state.prediction.error = "A live prediction update could not be read.";
    renderPrediction();
    return;
  }

  const payload = parsed && typeof parsed.data === "object" && parsed.data !== null ? parsed.data : parsed;
  const eventType = String(parsed.type || payload.type || explicitType || "prediction").toLowerCase();
  if (eventType === "heartbeat" || payload.heartbeat === true) {
    state.prediction.lastReceivedAt = Date.now();
    state.prediction.streamConnected = true;
    state.prediction.streamFailed = false;
    state.prediction.error = null;
    renderPrediction();
    return;
  }

  const orderKey = PredictionBoard.eventOrderKey(parsed, event.lastEventId);
  if (!PredictionBoard.isNewerOrder(orderKey, state.prediction.lastOrderKey)) return;

  const incomingPrediction = payload.prediction ||
    (payload.success_probability != null ? payload : null);
  const incomingBenchId = payload.bench_id ||
    (payload.test_run && payload.test_run.bench_id) ||
    (incomingPrediction && incomingPrediction.bench_id);
  if (incomingBenchId && incomingBenchId !== state.prediction.selectedBenchId) return;

  state.prediction.lastOrderKey = orderKey;
  state.prediction.lastReceivedAt = Date.now();
  state.prediction.streamConnected = true;
  state.prediction.streamFailed = false;
  state.prediction.error = null;

  if (incomingPrediction) {
    state.prediction.history = PredictionBoard.mergeHistory(
      state.prediction.history,
      incomingPrediction,
      window.LABMATE_CONFIG.predictionMaxHistoryPoints
    );
  }
  const timelineEvents = [];
  if (payload.timeline_event) timelineEvents.push(payload.timeline_event);
  if (payload.event && typeof payload.event === "object") timelineEvents.push(payload.event);
  if (Array.isArray(payload.events)) timelineEvents.push(...payload.events);
  if (timelineEvents.length) appendPredictionEvents(timelineEvents);

  const hasPredictionField = Object.prototype.hasOwnProperty.call(payload, "prediction");
  const hasTestRunField = Object.prototype.hasOwnProperty.call(payload, "test_run");
  const hasRunsField = Object.prototype.hasOwnProperty.call(payload, "available_test_runs");
  if (hasPredictionField || hasTestRunField || payload.state || hasRunsField) {
    setPredictionEnvelope(
      {
        state: payload.state || state.prediction.envelope.state,
        bench_id: payload.bench_id || state.prediction.selectedBenchId,
        test_run: hasTestRunField ? payload.test_run : state.prediction.envelope.test_run,
        prediction: hasPredictionField ? incomingPrediction : state.prediction.envelope.prediction,
        available_test_runs: hasRunsField
          ? payload.available_test_runs
          : state.prediction.envelope.available_test_runs,
      },
      { received: true }
    );
  } else if (incomingPrediction) {
    setPredictionEnvelope(
      {
        ...state.prediction.envelope,
        state: state.prediction.envelope.state === "collecting" ? "live" : state.prediction.envelope.state,
        prediction: incomingPrediction,
      },
      { received: true }
    );
  }
  renderPrediction();
}

function _startPredictionSse() {
  if (_predictionSseSource) _predictionSseSource.close();
  try {
    _predictionSseSource = new EventSource(apiUrl("/api/predictions/stream"));
  } catch (error) {
    state.prediction.streamFailed = true;
    state.prediction.error = error && error.message ? error.message : "Prediction stream could not start.";
    renderPrediction();
    return;
  }

  _predictionSseSource.onopen = () => {
    state.prediction.streamConnected = true;
    // Opening a socket is not itself fresh evidence; stale clears on the
    // first prediction or heartbeat delivered through the stream.
    renderPrediction();
  };
  _predictionSseSource.onmessage = (event) => _handlePredictionStreamEvent(event, "prediction");
  _predictionSseSource.addEventListener("prediction", (event) => _handlePredictionStreamEvent(event, "prediction"));
  _predictionSseSource.addEventListener("prediction_update", (event) => _handlePredictionStreamEvent(event, "prediction"));
  _predictionSseSource.addEventListener("context", (event) => _handlePredictionStreamEvent(event, "context"));
  _predictionSseSource.addEventListener("heartbeat", (event) => _handlePredictionStreamEvent(event, "heartbeat"));
  _predictionSseSource.onerror = () => {
    state.prediction.streamConnected = false;
    state.prediction.streamFailed = true;
    // Do not close: native EventSource retries and sends Last-Event-ID.
    renderPrediction();
  };

  if (_predictionFreshnessHandle) clearInterval(_predictionFreshnessHandle);
  _predictionFreshnessHandle = setInterval(() => {
    if (state.mode === "live") renderPrediction();
  }, 1000);
}

function _startSse() {
  if (_sseSource) { _sseSource.close(); _sseSource = null; }
  _sseSource = new EventSource(apiUrl("/api/sensors/stream"));
  _sseSource.onmessage = (e) => {
    try {
      state.sensors = JSON.parse(e.data);
      renderSensors();
    } catch (_) {}
  };
  _sseSource.onerror = () => {
    _sseSource.close();
    _sseSource = null;
  };
  _startPredictionSse();
}

function _stopSse() {
  if (_sseSource) { _sseSource.close(); _sseSource = null; }
  if (_predictionSseSource) { _predictionSseSource.close(); _predictionSseSource = null; }
  if (_predictionFreshnessHandle) {
    clearInterval(_predictionFreshnessHandle);
    _predictionFreshnessHandle = null;
  }
  state.prediction.streamConnected = false;
}

function setMode(mode) {
  state.mode = mode;
  localStorage.setItem("labmate_mode", mode);
  // #mode-demo-btn is commented out in index.html (Live mode is now
  // primary) -- the manual toggle button, not the demo data path itself,
  // which refreshAll() can still fall back to if the live backend fails.
  const demoBtn = document.getElementById("mode-demo-btn");
  if (demoBtn) demoBtn.classList.toggle("active", mode === "demo");
  document.getElementById("mode-live-btn").classList.toggle("active", mode === "live");
  // Live mode hides the scripted-demo-only panels (.demo-only in styles.css)
  // -- Demo mode keeps them, since they're driven by the static narrative
  // snapshot, not live data.
  document.body.classList.toggle("mode-live", mode === "live");
  document.body.classList.toggle("mode-demo", mode === "demo");
  if (pollHandle) clearInterval(pollHandle);
  _stopSse();
  refreshAll();
  if (mode === "live") {
    pollHandle = setInterval(refreshAll, window.LABMATE_CONFIG.pollIntervalMs);
    _startSse();
  }
}

function setTheme(theme) {
  document.documentElement.setAttribute("data-theme", theme);
  localStorage.setItem("labmate_theme", theme);
  const btn = document.getElementById("theme-toggle-btn");
  const moon = btn.querySelector(".theme-icon-moon");
  const sun = btn.querySelector(".theme-icon-sun");
  const isLight = theme === "light";
  // Icon shown = the theme a click switches TO.
  moon.hidden = isLight;
  sun.hidden = !isLight;
  btn.setAttribute("aria-label", isLight ? "Switch to dark theme" : "Switch to light theme");
}

function setupThemeToggle() {
  const current = document.documentElement.getAttribute("data-theme") === "light" ? "light" : "dark";
  setTheme(current);
  document.getElementById("theme-toggle-btn").addEventListener("click", () => {
    const next = document.documentElement.getAttribute("data-theme") === "light" ? "dark" : "light";
    setTheme(next);
  });
}

function showBanner(msg, warn) {
  const el = document.getElementById("status-banner");
  el.textContent = msg;
  el.className = warn ? "show warn" : "show";
}

function hideBanner() {
  document.getElementById("status-banner").className = "";
}

// -- rendering ------------------------------------------------------------------

function badge(text) {
  const label = text == null || text === "" ? "unknown" : String(text);
  return `<span class="badge ${safeClassToken(label)}">${escapeHtml(label)}</span>`;
}

function fmtTime(iso) {
  if (!iso) return "--";
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? "--" : date.toLocaleTimeString();
}

function render() {
  renderDevices();
  renderPrediction();
  renderHealthTrend();
  renderSensors();
  renderCurrentIncident();
  renderExplainability();
  renderTimeline();
  renderRootCause();
  renderSimilar();
  renderResponseActions();
  renderRecovery();
  renderFeedback();
  renderDemoControls();
  renderReadableDetail();
  renderLiveActions();
  renderChatHistory();
  notifyNewIncidentIfChatClosed();
}

function predictionRunId(testRun) {
  return testRun && (testRun.test_run_id || testRun.id) ? String(testRun.test_run_id || testRun.id) : null;
}

function predictionAvailableBenches() {
  const ids = new Set([state.prediction.selectedBenchId]);
  state.benchHealth.forEach((item) => item && item.bench_id && ids.add(String(item.bench_id)));
  state.sensors.forEach((item) => item && item.bench_id && ids.add(String(item.bench_id)));
  state.prediction.testRuns.forEach((item) => item && item.bench_id && ids.add(String(item.bench_id)));
  if (state.prediction.envelope.bench_id) ids.add(String(state.prediction.envelope.bench_id));
  return [...ids].filter(Boolean).sort((left, right) => left.localeCompare(right, undefined, { numeric: true }));
}

function predictionRunsForSelectedBench() {
  const combined = [
    ...state.prediction.testRuns,
    ...normalizeTestRuns(state.prediction.envelope.available_test_runs),
  ];
  if (state.prediction.envelope.test_run) combined.push(state.prediction.envelope.test_run);
  const unique = new Map();
  combined.forEach((run) => {
    const id = predictionRunId(run);
    if (id && (!run.bench_id || String(run.bench_id) === state.prediction.selectedBenchId)) unique.set(id, run);
  });
  return [...unique.values()].sort((left, right) => {
    const leftTime = PredictionBoard.toTimestamp(left.started_at) || 0;
    const rightTime = PredictionBoard.toTimestamp(right.started_at) || 0;
    return rightTime - leftTime;
  });
}

function predictionEffectiveEnvelope() {
  const predictionState = state.prediction;
  const envelope = predictionState.envelope || {};
  if (envelope.bench_id && String(envelope.bench_id) !== predictionState.selectedBenchId) {
    return {
      state: "no_active_test",
      bench_id: predictionState.selectedBenchId,
      test_run: null,
      prediction: null,
      available_test_runs: [],
    };
  }

  if (!predictionState.selectedTestRunId) return envelope;
  const currentRunId = predictionRunId(envelope.test_run);
  if (currentRunId === predictionState.selectedTestRunId) return envelope;
  const selectedRun = predictionRunsForSelectedBench().find(
    (run) => predictionRunId(run) === predictionState.selectedTestRunId
  );
  const points = state.prediction.history.filter(
    (point) => String(point.test_run_id || "") === predictionState.selectedTestRunId
  );
  const prediction = points.length ? points[points.length - 1] : null;
  const runStatus = selectedRun && selectedRun.status;
  return {
    state: runStatus === "completed" || runStatus === "aborted" ? "completed" : prediction ? "live" : "collecting",
    bench_id: predictionState.selectedBenchId,
    test_run: selectedRun || null,
    prediction,
    available_test_runs: envelope.available_test_runs || [],
  };
}

function predictionVisibleHistory(envelope) {
  const selectedRunId = state.prediction.selectedTestRunId || predictionRunId(envelope.test_run);
  let points = state.prediction.history.filter((point) => {
    if (point.bench_id && String(point.bench_id) !== state.prediction.selectedBenchId) return false;
    return !selectedRunId || !point.test_run_id || String(point.test_run_id) === selectedRunId;
  });
  if (envelope.prediction) {
    points = PredictionBoard.mergeHistory(
      points,
      envelope.prediction,
      window.LABMATE_CONFIG.predictionMaxHistoryPoints
    );
  }
  return points;
}

function predictionVisibleEvents(envelope) {
  const selectedRunId = state.prediction.selectedTestRunId || predictionRunId(envelope.test_run);
  return state.prediction.events.filter((event) => {
    if (event.bench_id && String(event.bench_id) !== state.prediction.selectedBenchId) return false;
    return !selectedRunId || !event.test_run_id || String(event.test_run_id) === selectedRunId;
  });
}

function renderPredictionSelectors() {
  const predictionState = state.prediction;
  const benchSelect = document.getElementById("prediction-bench-select");
  const activeBench = predictionState.selectedBenchId;
  benchSelect.replaceChildren();
  predictionAvailableBenches().forEach((benchId) => {
    const option = document.createElement("option");
    option.value = benchId;
    option.textContent = `Bench ${benchId}`;
    option.selected = benchId === activeBench;
    benchSelect.append(option);
  });

  const runs = predictionRunsForSelectedBench();
  const selectableRuns = runs.filter((run) => run.status === "running" || run.status === "queued");
  const runOptions = selectableRuns.length > 1 ? selectableRuns : runs.length > 1 ? runs : [];
  const testControl = document.getElementById("prediction-test-control");
  const testSelect = document.getElementById("prediction-test-select");
  testControl.hidden = runOptions.length <= 1;
  testSelect.replaceChildren();
  if (runOptions.length <= 1) predictionState.selectedTestRunId = null;
  if (runOptions.length > 1) {
    const currentId = predictionRunId(state.prediction.envelope.test_run);
    if (!predictionState.selectedTestRunId || !runOptions.some((run) => predictionRunId(run) === predictionState.selectedTestRunId)) {
      predictionState.selectedTestRunId = currentId || predictionRunId(runOptions[0]);
    }
    runOptions.forEach((run) => {
      const id = predictionRunId(run);
      const option = document.createElement("option");
      option.value = id;
      const pipeline = run.pipeline_id ? `Pipeline ${run.pipeline_id}` : `Run ${id}`;
      const testType = run.test_type ? ` · ${String(run.test_type).replace(/_/g, " ")}` : "";
      option.textContent = `${pipeline}${testType}`;
      option.selected = id === predictionState.selectedTestRunId;
      testSelect.append(option);
    });
  }

  document.querySelectorAll("[data-prediction-window]").forEach((button) => {
    button.setAttribute(
      "aria-pressed",
      String(Number(button.dataset.predictionWindow) === predictionState.windowMinutes)
    );
  });
}

function predictionPanelState(envelope) {
  return PredictionBoard.derivePanelState(envelope, {
    mode: state.prediction.dataMode,
    nowMs: Date.now(),
    lastReceivedAt: state.prediction.lastReceivedAt,
    staleAfterMs: window.LABMATE_CONFIG.predictionStaleAfterMs,
    streamFailed: state.mode === "live" && state.prediction.streamFailed,
    error: state.prediction.error,
  });
}

function predictionStateCopy(panelState, envelope) {
  if (panelState === "live") return "Live";
  if (panelState === "stale") return "Stale";
  if (panelState === "collecting") return "Collecting";
  if (panelState === "no-active-test") return "Waiting";
  if (panelState === "unavailable") return "Unavailable";
  if (panelState === "error") return "Error";
  const outcome = envelope.test_run && envelope.test_run.outcome;
  return outcome && outcome !== "unknown" ? `Completed · ${outcome}` : "Completed";
}

function predictionEmptyCopy(panelState) {
  if (panelState === "collecting") return "Collecting readings...";
  if (panelState === "no-active-test") return "Waiting for an active test";
  if (panelState === "unavailable") return "Prediction model unavailable";
  return "Prediction data is unavailable.";
}

function formatPredictionFreshness(prediction, panelState) {
  const generatedAt = PredictionBoard.predictionTimestamp(prediction);
  if (generatedAt == null) return "Unknown";
  const time = new Date(generatedAt).toLocaleTimeString([], { hour: "numeric", minute: "2-digit", second: "2-digit" });
  if (state.prediction.dataMode === "demo") return `Demo replay · ${time}`;
  const seconds = Math.max(0, Math.floor((Date.now() - generatedAt) / 1000));
  if (panelState === "completed") return `Final estimate · ${time}`;
  if (panelState === "stale") return `${seconds}s old · stale`;
  return seconds < 2 ? "Just now" : `${seconds}s ago`;
}

function predictionDisplayFactors(prediction, direction) {
  return (Array.isArray(prediction && prediction.contributing_factors)
    ? prediction.contributing_factors
    : [])
    .filter((factor) => {
      const name = String((factor && factor.name) || "").toLowerCase();
      if (name === "baseline") return false;
      if (name === "sensor_freshness" && factor.direction === "neutral") return false;
      return factor.direction === direction;
    })
    .sort(
      (left, right) =>
        Math.abs(Number(right.impact_percentage_points) || 0) -
        Math.abs(Number(left.impact_percentage_points) || 0)
    )
    .slice(0, 2);
}

function renderPredictionDriverList(elementId, factors, direction) {
  const element = document.getElementById(elementId);
  if (!factors.length) {
    element.innerHTML = `<li><span aria-hidden="true">—</span><span>No material ${escapeHtml(direction)} driver</span></li>`;
    return;
  }
  element.innerHTML = factors
    .map((factor) => {
      const impact = Number(factor.impact_percentage_points);
      const impactLabel = Number.isFinite(impact)
        ? `${impact > 0 ? "+" : ""}${impact.toFixed(1)} pp`
        : "--";
      const displayName = factor.display_name || factor.name || "Unknown factor";
      let observed = factor.observed_value;
      if (observed && typeof observed === "object") observed = JSON.stringify(observed);
      const observedLabel = observed == null || observed === "" ? "" : ` (${observed})`;
      const reason = factor.reason ? `<span class="prediction-driver-reason">${escapeHtml(factor.reason)}</span>` : "";
      return `<li>
        <span class="prediction-driver-impact ${safeClassToken(direction)}">${escapeHtml(impactLabel)}</span>
        <span>${escapeHtml(displayName)}${escapeHtml(observedLabel)}${reason}</span>
      </li>`;
    })
    .join("");
}

function predictionEventKind(event) {
  const raw = String(event.event_type || event.type || event.category || "event").toLowerCase();
  if (/outcome|passed|failed|pass|test_result/.test(raw)) return "outcome";
  if (/recovery|cooldown|rerun/.test(raw)) return "recovery";
  if (/incident/.test(raw)) return "incident";
  if (/pipeline|timeout|warning|failure|log/.test(raw)) return "pipeline";
  if (/sensor|threshold|temperature|humidity|motion/.test(raw)) return "sensor";
  return "incident";
}

function predictionEventCode(event, kind) {
  if (kind === "outcome") {
    const outcome = String(event.outcome || event.result || event.label || "").toLowerCase();
    return outcome.includes("fail") ? "X" : "✓";
  }
  return { sensor: "S", pipeline: "P", incident: "I", recovery: "R" }[kind] || "E";
}

function predictionEventDescription(event) {
  const type = event.event_type || event.type || "event";
  const label = event.label || String(type).replace(/_/g, " ");
  const detail = event.detail || event.description || "";
  return `${label}${detail ? ` — ${detail}` : ""}`;
}

function createSvgElement(name, attributes, text) {
  const element = document.createElementNS("http://www.w3.org/2000/svg", name);
  Object.entries(attributes || {}).forEach(([key, value]) => element.setAttribute(key, String(value)));
  if (text != null) element.textContent = String(text);
  return element;
}

function predictionPointDescription(point) {
  const source = point.source;
  const timestamp = new Date(point.timestamp).toLocaleString();
  const confidence = source.confidence_lower != null && source.confidence_upper != null
    && Math.abs(Number(source.confidence_upper) - Number(source.confidence_lower)) > 0.0001
    ? `, confidence interval ${PredictionBoard.formatPercent(source.confidence_lower)} to ${PredictionBoard.formatPercent(source.confidence_upper)}`
    : "";
  return `${timestamp}: estimated success likelihood ${PredictionBoard.formatPercent(point.probability)}${confidence}.`;
}

function setPredictionInspectionText(text) {
  document.getElementById("prediction-inspection").textContent = text;
}

function setPredictionEventInspection(event) {
  const timestamp = PredictionBoard.eventTimestamp(event);
  const time = timestamp == null ? "Unknown time" : new Date(timestamp).toLocaleString();
  // This is intentionally HTML only after every server-provided component
  // crosses the shared escaping boundary (raw log/event detail is untrusted).
  document.getElementById("prediction-inspection").innerHTML =
    `<strong>${escapeHtml(time)}</strong>: ${escapeHtml(predictionEventDescription(event))}`;
}

function addPredictionEventMarker(svg, marker) {
  const event = marker.source;
  const kind = predictionEventKind(event);
  const code = predictionEventCode(event, kind);
  const group = createSvgElement("g", {
    class: "prediction-event",
    role: "button",
    tabindex: "0",
    "aria-label": `${new Date(marker.timestamp).toLocaleString()}: ${predictionEventDescription(event)}`,
  });
  group.append(createSvgElement("title", {}, predictionEventDescription(event)));
  group.append(
    createSvgElement("circle", {
      class: "prediction-event-hit",
      cx: marker.x,
      cy: marker.y,
      r: 16,
    })
  );
  if (kind === "sensor") {
    group.append(
      createSvgElement("path", {
        class: `prediction-event-marker ${kind}`,
        d: `M${marker.x},${marker.y - 6} L${marker.x + 7},${marker.y + 6} L${marker.x - 7},${marker.y + 6} Z`,
      })
    );
  } else if (kind === "pipeline") {
    group.append(
      createSvgElement("rect", {
        class: `prediction-event-marker ${kind}`,
        x: marker.x - 6,
        y: marker.y - 6,
        width: 12,
        height: 12,
      })
    );
  } else if (kind === "incident") {
    group.append(
      createSvgElement("path", {
        class: `prediction-event-marker ${kind}`,
        d: `M${marker.x},${marker.y - 7} L${marker.x + 7},${marker.y} L${marker.x},${marker.y + 7} L${marker.x - 7},${marker.y} Z`,
      })
    );
  } else {
    group.append(
      createSvgElement("circle", {
        class: `prediction-event-marker ${kind}`,
        cx: marker.x,
        cy: marker.y,
        r: 7,
      })
    );
  }
  group.append(
    createSvgElement("text", { class: "prediction-event-code", x: marker.x, y: marker.y + 3 }, code)
  );
  group.addEventListener("focus", () => setPredictionEventInspection(event));
  group.addEventListener("pointerenter", () => setPredictionEventInspection(event));
  group.addEventListener("click", () => setPredictionEventInspection(event));
  svg.append(group);
}

function predictionBandColor(probability) {
  if (probability >= 0.8) return "var(--green)";
  if (probability >= 0.6) return "var(--yellow)";
  return "var(--red)";
}

function renderPredictionGraph(points, events, panelState) {
  const svg = document.getElementById("prediction-chart");
  const chartWidth = Math.max(320, Math.min(720, Math.round(svg.clientWidth || 720)));
  const latestPoint = points.reduce(
    (latest, point) => Math.max(latest, PredictionBoard.predictionTimestamp(point) || 0),
    0
  );
  const latestEvent = events.reduce(
    (latest, event) => Math.max(latest, PredictionBoard.eventTimestamp(event) || 0),
    0
  );
  const latestEvidence = Math.max(latestPoint, latestEvent) || Date.now();
  const anchorMs = panelState === "live" && state.prediction.dataMode === "live" ? Date.now() : latestEvidence;
  const model = PredictionBoard.buildChartModel(points, events, {
    width: chartWidth,
    height: 286,
    minutes: state.prediction.windowMinutes,
    anchorMs,
    maxPoints: window.LABMATE_CONFIG.predictionMaxRenderedPoints,
  });
  state.prediction.chartModel = model;
  svg.setAttribute("viewBox", `0 0 ${model.width} ${model.height}`);

  // Visible confirmation that the 5/15/60 min buttons actually changed the
  // window -- the SVG always scales to fill its box regardless of the
  // underlying duration, so the tick labels were previously the only (easy
  // to miss) signal that anything had changed.
  const captionEl = document.getElementById("prediction-window-caption");
  if (captionEl) {
    const timeFmt = { hour: "numeric", minute: "2-digit" };
    captionEl.textContent = `Last ${state.prediction.windowMinutes} min · ${new Date(model.startMs).toLocaleTimeString([], timeFmt)}–${new Date(model.endMs).toLocaleTimeString([], timeFmt)}`;
  }
  if (state.prediction.inspectedPointIndex == null || state.prediction.inspectedPointIndex >= model.points.length) {
    state.prediction.inspectedPointIndex = model.points.length ? model.points.length - 1 : null;
  }

  svg.replaceChildren();
  svg.append(
    createSvgElement("title", { id: "prediction-chart-title" }, "Test success estimate over time"),
    createSvgElement(
      "desc",
      { id: "prediction-chart-description" },
      "The vertical axis runs from zero to one hundred percent. Use left and right arrow keys to inspect points. Event markers use S for sensor, P for pipeline, I for incident, R for recovery, and a check or X for outcomes."
    )
  );

  // Zone meaning (likely/watch/high-risk) now lives in the static legend
  // above the chart instead of painted bands + inline labels fighting the
  // data line for attention. Only the two threshold lines (60%/80%) are
  // drawn; the other tick values still get an axis number, just no line,
  // so the chart isn't a wall of horizontal rules.
  const gradientId = "prediction-area-gradient";
  const defs = createSvgElement("defs", {});
  const gradient = createSvgElement("linearGradient", { id: gradientId, x1: "0", y1: "0", x2: "0", y2: "1" });
  gradient.append(
    createSvgElement("stop", { offset: "0%", "stop-color": "var(--accent)", "stop-opacity": "0.22" }),
    createSvgElement("stop", { offset: "100%", "stop-color": "var(--accent)", "stop-opacity": "0" })
  );
  defs.append(gradient);
  svg.append(defs);

  model.yTicks.forEach((tick) => {
    const threshold = tick.value === 0.6 || tick.value === 0.8;
    if (threshold) {
      svg.append(
        createSvgElement("line", {
          class: "prediction-grid-line threshold",
          x1: model.margins.left,
          x2: model.width - model.margins.right,
          y1: tick.y,
          y2: tick.y,
        })
      );
    }
    svg.append(
      createSvgElement(
        "text",
        { class: "prediction-axis-label", x: model.margins.left - 8, y: tick.y + 3, "text-anchor": "end" },
        `${Math.round(tick.value * 100)}%`
      )
    );
  });
  model.xTicks.forEach((tick) => {
    svg.append(
      createSvgElement(
        "text",
        {
          class: "prediction-axis-label",
          x: tick.x,
          y: model.height - 15,
          "text-anchor": "middle",
        },
        new Date(tick.timestamp).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })
      )
    );
  });

  // A transparent plot-area target makes hover/tap inspection work between
  // sparse points. It sits behind lines and event markers so their own
  // keyboard/click behavior remains available.
  svg.append(
    createSvgElement("rect", {
      class: "prediction-hit-target",
      x: model.margins.left,
      y: model.margins.top,
      width: model.plotWidth,
      height: model.plotHeight,
    })
  );

  if (model.linePath && model.points.length > 1) {
    const baselineY = model.margins.top + model.plotHeight;
    const first = model.points[0];
    const last = model.points[model.points.length - 1];
    const areaPath = `${model.linePath} L${last.x.toFixed(2)},${baselineY.toFixed(2)} L${first.x.toFixed(2)},${baselineY.toFixed(2)} Z`;
    svg.append(createSvgElement("path", { class: "prediction-area-fill", d: areaPath, fill: `url(#${gradientId})` }));
  }
  // Color the line itself by risk band (matching the legend above) instead
  // of a single flat accent color, so "likely/watch/high risk" is actually
  // visible on the chart, not just implied by the legend and thresholds.
  // Drawn as short per-segment straight lines (colored by that segment's
  // average value) rather than one smoothed path, since a single <path>
  // can only take one stroke color.
  for (let index = 0; index < model.points.length - 1; index += 1) {
    const start = model.points[index];
    const end = model.points[index + 1];
    const segmentColor = predictionBandColor((start.probability + end.probability) / 2);
    svg.append(
      createSvgElement("path", {
        class: "prediction-line",
        d: `M${start.x.toFixed(2)},${start.y.toFixed(2)} L${end.x.toFixed(2)},${end.y.toFixed(2)}`,
        // An inline `style` (not a bare `stroke` presentation attribute) is
        // required to actually win over the .prediction-line stylesheet
        // rule's stroke color -- presentation attributes lose that fight.
        style: `stroke: ${segmentColor};`,
      })
    );
  }
  model.points.forEach((point, index) => {
    const isCurrent = index === model.points.length - 1;
    const circle = createSvgElement("circle", {
      class: `prediction-point${isCurrent ? " current" : ""}`,
      cx: point.x,
      cy: point.y,
      r: isCurrent ? 4 : 1.5,
      // style (not a bare `fill` attribute) to win over the stylesheet's
      // .prediction-point.current fill color, same reasoning as the line.
      ...(isCurrent ? { style: `fill: ${predictionBandColor(point.probability)};` } : {}),
    });
    circle.append(createSvgElement("title", {}, predictionPointDescription(point)));
    svg.append(circle);
  });

  // Event markers (the annotations lane) were cut per user feedback -- they
  // still read as clutter in the corner even capped/repositioned.
  // addPredictionEventMarker() is left defined but unused, not deleted, in
  // case a future pass wants them back in some other form.
}

function renderPrediction() {
  renderPredictionSelectors();
  const envelope = predictionEffectiveEnvelope();
  const panelState = predictionPanelState(envelope);
  const prediction = envelope.prediction;
  const points = predictionVisibleHistory(envelope);
  const events = predictionVisibleEvents(envelope);
  state.prediction.renderedState = panelState;

  const stateElement = document.getElementById("prediction-state");
  stateElement.textContent = predictionStateCopy(panelState, envelope);
  stateElement.className = `prediction-state ${safeClassToken(panelState)}`;

  const errorElement = document.getElementById("prediction-error");
  errorElement.hidden = panelState !== "error";
  if (!errorElement.hidden) errorElement.textContent = state.prediction.error || "Prediction data is unavailable.";

  const emptyElement = document.getElementById("prediction-empty");
  const contentElement = document.getElementById("prediction-content");
  const hasPrediction = Boolean(prediction && prediction.success_probability != null);
  emptyElement.hidden = hasPrediction || panelState === "error";
  contentElement.hidden = !hasPrediction;
  if (!emptyElement.hidden) {
    const canStartTestRun = panelState === "no-active-test" && state.mode === "live";
    emptyElement.innerHTML = canStartTestRun
      ? `${escapeHtml(predictionEmptyCopy(panelState))}
         <button type="button" class="action-btn" onclick="actionStartTestRun()">Start Test Run</button>`
      : escapeHtml(predictionEmptyCopy(panelState));
  }

  if (!hasPrediction) {
    document.getElementById("prediction-chart-summary").textContent = PredictionBoard.buildSummary({
      state: panelState,
      benchId: state.prediction.selectedBenchId,
    });
    return;
  }

  const modelStatus = String(prediction.model_status || "uncalibrated").toLowerCase();
  const calibrated = modelStatus === "calibrated";
  const modelStatusLabels = {
    calibrated: "Calibrated",
    uncalibrated: "Uncalibrated",
    synthetic_only: "Synthetic only",
    unavailable: "Unavailable",
  };
  const run = envelope.test_run || {};
  const context = run.pipeline_id
    ? ` · Pipeline ${run.pipeline_id}${run.test_type ? ` / ${String(run.test_type).replace(/_/g, " ")}` : ""}`
    : run.test_type ? ` · ${String(run.test_type).replace(/_/g, " ")}` : "";
  document.getElementById("prediction-label").textContent =
    `${calibrated ? "Test success probability" : "Estimated success likelihood"}${context}`;
  const valueElement = document.getElementById("prediction-value");
  valueElement.value = PredictionBoard.formatPercent(prediction.success_probability);
  valueElement.textContent = PredictionBoard.formatPercent(prediction.success_probability);
  valueElement.setAttribute(
    "aria-label",
    `${calibrated ? "Test success probability" : "Estimated success likelihood"} ${PredictionBoard.formatPercent(prediction.success_probability)}`
  );
  const modelStatusElement = document.getElementById("prediction-model-status");
  modelStatusElement.textContent = modelStatusLabels[modelStatus] || "Uncalibrated";
  modelStatusElement.className = `badge ${safeClassToken(modelStatus)}`;

  const latestPoint = Math.max(
    ...points.map((point) => PredictionBoard.predictionTimestamp(point) || 0),
    ...events.map((event) => PredictionBoard.eventTimestamp(event) || 0),
    0
  );
  const liveAnchor = panelState === "live" && state.prediction.dataMode === "live" ? Date.now() : latestPoint || Date.now();
  const visiblePoints = PredictionBoard.filterHistory(points, state.prediction.windowMinutes, liveAnchor);
  const delta = PredictionBoard.calculateDelta(visiblePoints);
  const deltaElement = document.getElementById("prediction-delta");
  deltaElement.value = PredictionBoard.formatDelta(delta);
  deltaElement.textContent = PredictionBoard.formatDelta(delta);
  deltaElement.className = delta > 0.05 ? "positive" : delta < -0.05 ? "negative" : "";
  deltaElement.setAttribute("aria-label", `${Math.abs(delta).toFixed(1)} percentage points ${delta > 0 ? "higher" : delta < 0 ? "lower" : "unchanged"}`);

  renderPredictionGraph(points, events, panelState);
  renderPredictionDriverList(
    "prediction-drivers-negative",
    predictionDisplayFactors(prediction, "negative"),
    "negative"
  );
  renderPredictionDriverList(
    "prediction-drivers-positive",
    predictionDisplayFactors(prediction, "positive"),
    "positive"
  );
  document.getElementById("prediction-model-name").textContent =
    `${prediction.model_name || "isolation-forest-numpy"} · ${prediction.model_version || "unknown"}`;
  document.getElementById("prediction-data-quality").textContent =
    String(prediction.data_quality_status || "unknown").replace(/_/g, " ");
  document.getElementById("prediction-sample-count").textContent =
    prediction.sample_count == null ? "--" : Number(prediction.sample_count).toLocaleString();
  document.getElementById("prediction-freshness").textContent =
    formatPredictionFreshness(prediction, panelState);
  document.getElementById("prediction-trend").textContent =
    envelope.trend && envelope.trend.message ? envelope.trend.message : "--";
  document.getElementById("prediction-chart-summary").textContent = PredictionBoard.buildSummary({
    state: panelState,
    benchId: state.prediction.selectedBenchId,
    prediction,
    points: visiblePoints,
    delta,
    windowMinutes: state.prediction.windowMinutes,
  });
}

function renderDevices() {
  const el = document.getElementById("device-roles");
  // Not actually wired up (deferred stretch goal, always simulated) --
  // showing it in Live mode just reads as a broken/fake device.
  const devices = state.mode === "live" ? state.devices.filter((d) => d.device_id !== "cloud-ai-100") : state.devices;
  if (!devices.length) {
    el.innerHTML = `<div class="empty-state">No device data.</div>`;
    return;
  }
  el.innerHTML = devices
    .map(
      (d) => `
    <div class="mini-card">
      <div class="label">${escapeHtml(String(d.type || "unknown").replace(/_/g, " "))}</div>
      <div class="value">${escapeHtml(d.display_name)}</div>
      <div class="sub">${badge(d.status)} ${badge(d.mode)}</div>
      <div class="sub">${escapeHtml(d.role)}</div>
    </div>`
    )
    .join("");
}

function renderHealthTrend() {
  const svg = document.getElementById("health-trend-chart");
  const valueEl = document.getElementById("health-trend-value");
  const arrowEl = document.getElementById("health-trend-arrow");
  if (!svg || !valueEl || !arrowEl) return;

  const bench = focusBenchId();
  const current = state.benchHealth.find((h) => h && String(h.bench_id) === String(bench));
  if (!current) {
    svg.innerHTML = "";
    valueEl.textContent = "--";
    arrowEl.textContent = "→";
    arrowEl.className = "trend-arrow";
    return;
  }

  const score = MiniCharts.clamp(Number(current.health_score), 0, 100);
  // Bench Health has no history endpoint -- one point is appended locally
  // per poll tick when the score actually changes, building a real trend
  // out of genuine observations instead of a fabricated curve.
  const history = state.healthHistory[bench] || (state.healthHistory[bench] = []);
  if (!history.length || history[history.length - 1].score !== score) {
    history.push({ t: Date.now(), score });
    while (history.length > 20) history.shift();
  }

  const width = 300;
  const height = 120;
  const values = history.length ? history.map((point) => point.score) : [score];
  const plot = MiniCharts.buildPlot(values, { width, height, domainMin: 0, domainMax: 100, padding: 8 });
  const fillColor = score >= 70 ? "var(--green)" : score >= 40 ? "var(--yellow)" : "var(--red)";
  if (plot.points.length > 1) {
    const area = MiniCharts.areaPath(plot.points, height - 8);
    const line = MiniCharts.smoothPath(plot.points);
    svg.innerHTML = `<path d="${area}" fill="${fillColor}" opacity="0.18"></path><path d="${line}" fill="none" stroke="${fillColor}" stroke-width="2" stroke-linecap="round"></path>`;
  } else {
    const point = plot.points[0];
    svg.innerHTML = `<circle cx="${point.x.toFixed(1)}" cy="${point.y.toFixed(1)}" r="3" fill="${fillColor}"></circle>`;
  }

  valueEl.textContent = String(Math.round(score));
  valueEl.style.color = fillColor;
  const delta = score - values[0];
  let direction = "flat";
  let arrow = "→";
  if (delta > 2) {
    direction = "up";
    arrow = "↑";
  } else if (delta < -2) {
    direction = "down";
    arrow = "↓";
  }
  arrowEl.textContent = arrow;
  arrowEl.className = `trend-arrow ${direction}`;
}

// Cosmetic early-warning thresholds for the sparkline bands/stat cards --
// deliberately independent of the backend's incident-trigger thresholds
// (config.py's temperature_threshold_c=38/humidity_threshold_pct=60): this
// panel gives an earlier visual heads-up, it does not claim to be the
// incident indicator (Bench Health / the LED already are that).
const SENSOR_TEMP_WARN_C = 30;
const SENSOR_TEMP_CRIT_C = 35;
const SENSOR_HUMIDITY_WARN_PCT = 60;
const SENSOR_HUMIDITY_CRIT_PCT = 75;

function focusBenchId() {
  return state.prediction.selectedBenchId || "B3";
}

function sensorHistoryForBench(benchId, limit) {
  const fromSnapshot = state.sensors
    .filter((r) => r && String(r.bench_id) === String(benchId))
    .slice()
    .sort((a, b) => (PredictionBoard.toTimestamp(a.timestamp) || 0) - (PredictionBoard.toTimestamp(b.timestamp) || 0));

  if (fromSnapshot.length > 1) {
    // Demo mode's static export already has real multi-point history --
    // use it directly rather than shadowing it with the accumulator below.
    return fromSnapshot.slice(-limit);
  }

  const latest = fromSnapshot[0] || null;
  const history = state.sensorHistory[benchId] || (state.sensorHistory[benchId] = []);
  if (latest) {
    const latestTimestamp = PredictionBoard.toTimestamp(latest.timestamp);
    const lastEntry = history[history.length - 1];
    if (!lastEntry || PredictionBoard.toTimestamp(lastEntry.timestamp) !== latestTimestamp) {
      history.push(latest);
      while (history.length > limit) history.shift();
    }
  }
  return history;
}

function statusLevel(value, warnAt, critAt) {
  if (value >= critAt) return "critical";
  if (value >= warnAt) return "warning";
  return "ok";
}

function renderSensorSparkline(readings) {
  const svg = document.getElementById("sensor-sparkline");
  if (!svg) return;
  if (readings.length < 2) {
    svg.innerHTML = "";
    return;
  }
  const width = 300;
  const height = 120;
  const temps = readings.map((r) => Number(r.temperature_c));
  const humidity = readings.map((r) => Number(r.humidity_pct));
  const domainMin = Math.min(0, ...temps, ...humidity);
  const domainMax = Math.max(SENSOR_TEMP_CRIT_C, SENSOR_HUMIDITY_CRIT_PCT, ...temps, ...humidity);
  const options = { width, height, domainMin, domainMax, padding: 8 };
  const tempPlot = MiniCharts.buildPlot(temps, options);
  const humidityPlot = MiniCharts.buildPlot(humidity, options);
  const tempCritY = tempPlot.yFor(SENSOR_TEMP_CRIT_C);
  const humidityCritY = humidityPlot.yFor(SENSOR_HUMIDITY_CRIT_PCT);
  const tempPath = MiniCharts.smoothPath(tempPlot.points);
  const humidityPath = MiniCharts.smoothPath(humidityPlot.points);

  svg.innerHTML = `
    <defs>
      <clipPath id="temp-danger-clip"><rect x="0" y="0" width="${width}" height="${Math.max(0, tempCritY).toFixed(1)}"></rect></clipPath>
      <clipPath id="humidity-danger-clip"><rect x="0" y="0" width="${width}" height="${Math.max(0, humidityCritY).toFixed(1)}"></rect></clipPath>
    </defs>
    <rect class="sensor-danger-zone temp" x="0" y="0" width="${width}" height="${Math.max(0, tempCritY).toFixed(1)}"></rect>
    <rect class="sensor-danger-zone humidity" x="0" y="0" width="${width}" height="${Math.max(0, humidityCritY).toFixed(1)}"></rect>
    <path d="${humidityPath}" fill="none" stroke="var(--cyan)" stroke-width="2" stroke-linecap="round"></path>
    <path d="${humidityPath}" fill="none" stroke="var(--red)" stroke-width="2" stroke-linecap="round" clip-path="url(#humidity-danger-clip)"></path>
    <path d="${tempPath}" fill="none" stroke="var(--accent)" stroke-width="2" stroke-linecap="round"></path>
    <path d="${tempPath}" fill="none" stroke="var(--red)" stroke-width="2" stroke-linecap="round" clip-path="url(#temp-danger-clip)"></path>
  `;
}

function sensorStatCard(label, value, level) {
  const statusText = { ok: "OK", warning: "Warning", critical: "Critical" }[level];
  const icon = { ok: "✅", warning: "⚠️", critical: "🔴" }[level];
  return `<div class="stat-card status-${level}">
    <div class="stat-label">${escapeHtml(label)}</div>
    <div class="stat-value">${escapeHtml(value)}</div>
    <div class="stat-status">${icon} ${statusText}</div>
  </div>`;
}

function renderSensorStatCards(latest) {
  const el = document.getElementById("sensor-stat-cards");
  if (!latest) {
    el.innerHTML = `<div class="empty-state">No sensor readings yet.</div>`;
    return;
  }
  const temp = Number(latest.temperature_c);
  const humidity = Number(latest.humidity_pct);
  // Motion card commented out, not deleted -- no motion sensor on the
  // current hardware. Uncomment both this and the "Motion" card below
  // together if it comes back.
  // const motion = Boolean(latest.motion);
  el.innerHTML = [
    sensorStatCard("Temp", `${temp.toFixed(1)}°C`, statusLevel(temp, SENSOR_TEMP_WARN_C, SENSOR_TEMP_CRIT_C)),
    sensorStatCard(
      "Humidity",
      `${humidity.toFixed(1)}%`,
      statusLevel(humidity, SENSOR_HUMIDITY_WARN_PCT, SENSOR_HUMIDITY_CRIT_PCT)
    ),
    // sensorStatCard("Motion", motion ? "YES" : "NO", motion ? "warning" : "ok"),
  ].join("");
}

function renderSensors() {
  const history = sensorHistoryForBench(focusBenchId(), 20);
  renderSensorSparkline(history);
  renderSensorStatCards(history.length ? history[history.length - 1] : null);
}

function renderExplainability() {
  const el = document.getElementById("explainability");
  const ex = state.explanation;
  if (!ex) {
    el.innerHTML = `<div class="empty-state">No explanation yet -- run an investigation first.</div>`;
    return;
  }
  const factors = ex.confidence_factors || {};
  const factorRows = Object.entries(factors)
    .map(([k, v]) => `<tr><td>${escapeHtml(k.replace(/_/g, " "))}</td><td>${(Number(v) * 100).toFixed(0)}%</td></tr>`)
    .join("");
  const evidence = (ex.rag_evidence || []).map(e => `<li>${escapeHtml(e)}</li>`).join("");
  el.innerHTML = `
    <p><strong>Severity reason:</strong> ${escapeHtml(ex.severity_reason || "--")}</p>
    <div class="explain-row">
      <span class="explain-label">Physical signal</span>
      <span>${escapeHtml(ex.physical_reason || "none")}</span>
    </div>
    <div class="explain-row">
      <span class="explain-label">Digital signal</span>
      <span>${escapeHtml(ex.digital_reason || "none")}</span>
    </div>
    <div class="explain-row">
      <span class="explain-label">Time gap</span>
      <span>${ex.time_gap_seconds != null ? ex.time_gap_seconds.toFixed(1) + "s" : "--"}</span>
    </div>
    <div class="explain-row">
      <span class="explain-label">Bench match</span>
      <span>${ex.bench_match ? "yes" : "no"}</span>
    </div>
    <div class="explain-row">
      <span class="explain-label">Correlation confidence</span>
      <span>${(ex.correlation_confidence * 100).toFixed(0)}%</span>
    </div>
    ${factorRows ? `<table style="margin-top:8px"><thead><tr><th>Factor</th><th>Score</th></tr></thead><tbody>${factorRows}</tbody></table>` : ""}
    ${evidence ? `<p style="margin-top:8px"><strong>RAG evidence used:</strong></p><ul style="font-size:0.8rem;color:var(--muted);padding-left:16px">${evidence}</ul>` : ""}
  `;
}

function renderCurrentIncident() {
  const el = document.getElementById("current-incident");
  const incident = state.incidents.find((i) => i.incident_id === state.currentIncidentId);
  if (!incident) {
    const hadHistory = state.incidents.length > 0;
    el.innerHTML = hadHistory
      ? `<div class="empty-state"><span class="led green"></span>All clear -- readings are back within threshold. Inject an anomaly from the Demo Control Panel below to raise a new one.</div>`
      : `<div class="empty-state">No active incident. Inject an anomaly from the Demo Control Panel below.</div>`;
    return;
  }
  const ledColor = { critical: "red", failure: "red", warning: "yellow", info: "green" }[incident.severity] || "green";
  el.innerHTML = `
    <p><span class="led ${ledColor}"></span><strong>${escapeHtml(incident.incident_id)}</strong> -- Bench ${escapeHtml(incident.bench_id)} ${badge(incident.severity)}</p>
    <p class="sub">Correlation confidence: ${(incident.correlation_confidence * 100).toFixed(0)}%</p>
    <pre class="json-view">${escapeHtml(JSON.stringify(incident.signals, null, 2))}</pre>
    ${state.explanation ? `<p class="sub">${escapeHtml(state.explanation.summary)}</p>` : ""}
  `;
}

function fmtRelativeTime(ms) {
  if (ms == null) return "";
  const seconds = Math.max(0, Math.round((Date.now() - ms) / 1000));
  if (seconds < 2) return "Just now";
  if (seconds < 60) return `${seconds}s ago`;
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  return `${Math.round(minutes / 60)}h ago`;
}

function renderTimeline() {
  const el = document.getElementById("incident-timeline");
  let items = [];
  if (state.demoTimeline && state.demoTimeline.steps) {
    items = state.demoTimeline.steps;
  } else if (state.responsePlan && state.responsePlan.timeline) {
    items = state.responsePlan.timeline;
  }
  if (!items.length) {
    el.innerHTML = `<li class="empty-state">No timeline yet.</li>`;
    return;
  }

  // The backend timeline is a plain, append-only list of strings with no
  // per-step timestamp -- "just now"/"3s ago" is tracked here instead, from
  // the moment this dashboard first observed each step, which is honest
  // for a live-polling view (and self-corrects for demo/new-incident
  // resets since the key embeds the step text, not just its position).
  const incidentOpen = Boolean(state.currentIncidentId) && !(state.recovery && state.recovery.final_result === "recovered");
  const seenKeys = new Set();
  el.innerHTML = items
    .map((step, index) => {
      const key = `${index}:${step}`;
      seenKeys.add(key);
      if (state.timelineFirstSeen[key] == null) state.timelineFirstSeen[key] = Date.now();
      const isLast = index === items.length - 1;
      const status = isLast && incidentOpen ? "active" : "done";
      const icon = status === "active"
        ? `<span class="step-spinner" aria-hidden="true"></span>`
        : `<span class="step-icon" aria-hidden="true">✅</span>`;
      return `<li class="${status}">${icon}<span class="step-label">${escapeHtml(step)}</span><span class="step-time">${escapeHtml(fmtRelativeTime(state.timelineFirstSeen[key]))}</span></li>`;
    })
    .join("");

  Object.keys(state.timelineFirstSeen).forEach((key) => {
    if (!seenKeys.has(key)) delete state.timelineFirstSeen[key];
  });
}

function _latestChatTurn() {
  // Root cause is only ever investigated on demand, via chat -- once the
  // user has asked at least one question, that's the real answer, not the
  // permanently "pending" automatic placeholder. Reused by renderRootCause,
  // renderSimilar, and formatReadableRootCause so all three panels agree.
  // Only valid when chat is anchored to the SAME incident currently being
  // displayed -- chat is sticky (state.chatIncidentId) and can point at an
  // older incident than currentIncidentId, and that answer must not leak
  // into a different incident's Root Cause / RAG panels.
  if (state.chatIncidentId !== state.currentIncidentId) return null;
  if (!state.chatHistory || !state.chatHistory.length) return null;
  // A smalltalk turn ("hi") is never a real investigation of the incident
  // -- skip back past any of those to the last turn that actually was.
  for (let index = state.chatHistory.length - 1; index >= 0; index -= 1) {
    if (state.chatHistory[index].kind !== "smalltalk") return state.chatHistory[index];
  }
  return null;
}

function renderRootCause() {
  const el = document.getElementById("root-cause");
  const r = state.rootCause;
  if (!r) {
    el.innerHTML = `<div class="empty-state">No root-cause report yet.</div>`;
    return;
  }
  if (r.generated_by === "pending") {
    const turn = _latestChatTurn();
    if (!turn) {
      el.innerHTML = `
        <div class="empty-state">Not yet investigated -- LabMate never calls the LLM automatically.
        Ask a question about this incident in the chat below to get a grounded root cause and fix.</div>
      `;
      return;
    }
    el.innerHTML = `
      <p><strong>${escapeHtml(turn.grounded_answer)}</strong></p>
      <p class="sub">From chat ("${escapeHtml(turn.question)}") -- generated by ${badge(turn.generated_by)}</p>
      <p class="sub">LLM suggestion: ${escapeHtml(turn.capability_answer)}</p>
    `;
    return;
  }
  el.innerHTML = `
    <p><strong>${escapeHtml(r.root_cause)}</strong></p>
    <p class="sub">Confidence: ${(r.confidence * 100).toFixed(0)}% -- generated by ${badge(r.generated_by)}</p>
    <p class="sub">Recommended fix: ${escapeHtml(r.recommended_fix)}</p>
  `;
}

function renderRagMatchChart(hits) {
  const svg = document.getElementById("rag-match-chart");
  if (!svg) return;
  if (!hits.length) {
    svg.innerHTML = "";
    return;
  }
  const width = 300;
  const height = 120;
  const top = hits.slice(0, 3);
  const barHeight = 22;
  const gap = (height - top.length * barHeight) / (top.length + 1);
  const labelWidth = 62;
  const barMaxWidth = width - labelWidth - 34;

  const defs = top
    .map(
      (_, index) => `
    <linearGradient id="rag-bar-gradient-${index}" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="var(--accent)"></stop>
      <stop offset="100%" stop-color="var(--cyan)"></stop>
    </linearGradient>`
    )
    .join("");

  const bars = top
    .map((hit, index) => {
      const y = gap + index * (barHeight + gap);
      const textY = (y + barHeight / 2 + 4).toFixed(1);
      const pct = MiniCharts.clamp(Number(hit.similarity) * 100, 0, 100);
      const barWidth = Math.max(2, (pct / 100) * barMaxWidth);
      return `
      <text x="0" y="${textY}" fill="var(--muted)" font-size="10">${escapeHtml(String(hit.ref_id || "--").slice(0, 9))}</text>
      <rect x="${labelWidth}" y="${y.toFixed(1)}" width="${barWidth.toFixed(1)}" height="${barHeight}" rx="4" fill="url(#rag-bar-gradient-${index})"></rect>
      <text x="${(labelWidth + barWidth + 6).toFixed(1)}" y="${textY}" fill="var(--text)" font-size="11" font-weight="700">${pct.toFixed(0)}%</text>`;
    })
    .join("");

  svg.innerHTML = `<defs>${defs}</defs>${bars}`;
}

function toggleEvidenceDesc(id, button) {
  const el = document.getElementById(id);
  if (!el) return;
  const expanded = el.classList.toggle("expanded");
  button.textContent = expanded ? "Show less" : "Show more";
}

function renderSimilar() {
  const el = document.getElementById("similar-incidents");
  let hits = (state.rootCause && state.rootCause.similar_incidents) || [];
  if (!hits.length) {
    const turn = _latestChatTurn();
    hits = (turn && turn.citations) || [];
  }
  hits = hits.slice().sort((a, b) => (Number(b.similarity) || 0) - (Number(a.similarity) || 0));
  renderRagMatchChart(hits);

  if (!hits.length) {
    el.innerHTML = `<div class="empty-state">No similar incidents retrieved.</div>`;
    return;
  }
  el.innerHTML = hits
    .map((h, index) => {
      const pct = Math.round((Number(h.similarity) || 0) * 100);
      const descId = `evidence-desc-${index}`;
      return `<div class="evidence-item ${index === 0 ? "top-match" : ""}">
        <span class="evidence-badge">${pct}% match</span>
        <span class="evidence-ticket">[${escapeHtml(h.source)}:${escapeHtml(h.ref_id)}]</span> ${escapeHtml(h.title)}
        <div class="evidence-desc" id="${descId}">${escapeHtml(h.resolution)}</div>
        <button type="button" class="evidence-toggle" onclick="toggleEvidenceDesc('${descId}', this)">Show more</button>
      </div>`;
    })
    .join("");

  requestAnimationFrame(() => {
    el.querySelectorAll(".evidence-desc").forEach((node) => {
      const toggle = node.nextElementSibling;
      if (toggle && toggle.classList.contains("evidence-toggle")) {
        toggle.hidden = node.scrollHeight <= node.clientHeight + 1;
      }
    });
  });
}

function renderResponseActions() {
  const el = document.getElementById("response-actions");
  const actions = (state.responsePlan && state.responsePlan.actions) || [];
  if (!actions.length) {
    el.innerHTML = `<li class="empty-state">No response plan yet.</li>`;
    return;
  }
  el.innerHTML = actions
    .map((a) => `<li><span>${escapeHtml(String(a.type || "unknown").replace(/_/g, " "))}</span> ${badge(a.status)}</li>`)
    .join("");
}

function renderRecovery() {
  const el = document.getElementById("recovery-workflow");
  const plan = state.recovery;
  if (!plan) {
    el.innerHTML = `<div class="empty-state">No recovery plan (only critical incidents get one).</div>`;
    return;
  }
  const steps = plan.steps
    .map((s) => `<li class="${s.status === "done" ? "active" : ""}">${escapeHtml(s.label)} ${badge(s.status)}${s.detail ? ` -- ${escapeHtml(s.detail)}` : ""}</li>`)
    .join("");
  el.innerHTML = `<p>${badge(plan.status)}</p><ol class="timeline">${steps}</ol>`;
}

function renderFeedback() {
  const el = document.getElementById("learning-feedback");
  const f = state.feedback;
  if (!f) {
    el.innerHTML = `<div class="empty-state">No feedback submitted yet for this incident.</div>`;
    return;
  }
  el.innerHTML = `
    <p>Recommendation correct: ${badge(f.recommendation_correct ? "yes" : "no")}</p>
    <p class="sub">Final resolution: ${escapeHtml(f.final_resolution)}</p>
    <p class="sub">Stored in RAG memory: ${f.should_store_in_rag ? "yes" : "no"}</p>
  `;
}

function renderDemoControls() {
  const el = document.getElementById("demo-controls");
  if (state.mode === "demo") {
    el.innerHTML = `
      <p class="sub">Static demo data -- no backend required. Switch to <strong>Live</strong> mode to drive a real backend interactively.</p>
      <div class="controls"><button class="action-btn" onclick="refreshAll()">Reload demo snapshot</button></div>
    `;
    return;
  }

  const hasIncident = !!state.currentIncidentId;
  const canRecover = state.recovery && state.recovery.status === "awaiting_authorization";
  const canStep = state.recovery && state.recovery.status === "in_progress";

  el.innerHTML = `
    <div class="controls">
      <button class="action-btn danger" onclick="actionReset()">Reset</button>
      <button class="action-btn" onclick="actionInjectSensor()">Inject Overheating (B3)</button>
      <button class="action-btn" onclick="actionInjectLog()">Inject Pipeline Timeout (B3)</button>
      <button class="action-btn primary" onclick="actionRun()">Run Investigation</button>
      <button class="action-btn" onclick="actionExecuteResponse()" ${hasIncident ? "" : "disabled"}>Execute Response</button>
      <button class="action-btn" onclick="actionAuthorizeRecovery()" ${canRecover ? "" : "disabled"}>Authorize Recovery</button>
      <button class="action-btn" onclick="actionStepRecovery()" ${canStep ? "" : "disabled"}>Step Recovery</button>
    </div>
    <form class="form-row" style="margin-top:12px" onsubmit="return actionSubmitFeedback(event)">
      <label>Feedback for ${escapeHtml(state.currentIncidentId || "(no incident)")}:</label>
      <div class="controls">
        <select id="feedback-correct"><option value="true">Recommendation was correct</option><option value="false">Recommendation was wrong</option></select>
      </div>
      <div class="form-row">
        <input type="text" id="feedback-resolution" placeholder="Final resolution notes" />
      </div>
      <button class="action-btn" type="submit" ${hasIncident ? "" : "disabled"}>Submit Feedback</button>
    </form>
  `;
}

// -- readable incident detail (replaces the old raw-JSON dump) --------------

function row(label, value, trustedValueHtml = false) {
  return `<div class="explain-row"><span class="explain-label">${escapeHtml(label)}</span><span>${trustedValueHtml ? value : escapeHtml(value)}</span></div>`;
}

function formatSignals(signals) {
  if (!signals || !Object.keys(signals).length) return "<p class=\"sub\">No signals recorded.</p>";
  let out = "";
  if (signals.physical) {
    const p = signals.physical;
    out += row("Physical", `temp ${p.temperature_c ?? "--"}C, humidity ${p.humidity_pct ?? "--"}%${p.threshold_c != null ? `, threshold ${p.threshold_c}C` : ""}`);
  }
  if (signals.digital) {
    const d = signals.digital;
    out += row("Digital", `pipeline ${d.pipeline_id ?? "--"}, event ${d.event_type ?? "--"}`);
  }
  return out || `<p class="sub">${escapeHtml(JSON.stringify(signals))}</p>`;
}

function formatReadableIncident() {
  const incident = state.incidents.find((i) => i.incident_id === state.currentIncidentId);
  if (!incident) return `<div class="empty-state">No active incident selected.</div>`;
  const ledColor = { critical: "red", failure: "red", warning: "yellow", info: "green" }[incident.severity] || "green";
  return `
    <p><span class="led ${ledColor}"></span><strong>${escapeHtml(incident.incident_id)}</strong> -- Bench ${escapeHtml(incident.bench_id)} ${badge(incident.severity)}</p>
    ${row("Detected at", fmtTime(incident.timestamp))}
    ${row("Correlation confidence", `${(incident.correlation_confidence * 100).toFixed(0)}%`)}
    ${formatSignals(incident.signals)}
  `;
}

function formatReadableExplanation() {
  const ex = state.explanation;
  if (!ex) return `<div class="empty-state">No explanation yet.</div>`;
  return `
    <p>${escapeHtml(ex.summary || "--")}</p>
    ${row("Physical reason", ex.physical_reason || "none")}
    ${row("Digital reason", ex.digital_reason || "none")}
    ${row("Bench match", ex.bench_match ? "yes" : "no")}
    ${row("Severity reason", ex.severity_reason || "--")}
  `;
}

function formatReadableRootCause() {
  const r = state.rootCause;
  if (!r) return `<div class="empty-state">No root-cause report yet.</div>`;
  if (r.generated_by === "pending") {
    const turn = _latestChatTurn();
    if (!turn) return `<div class="empty-state">Not yet investigated -- ask a question in the chat below.</div>`;
    return `
      <p><strong>${escapeHtml(turn.grounded_answer)}</strong></p>
      ${row("From chat", `"${turn.question}"`)}
      ${row("Generated by", badge(turn.generated_by), true)}
      ${row("LLM suggestion", turn.capability_answer)}
    `;
  }
  return `
    <p><strong>${escapeHtml(r.root_cause)}</strong></p>
    ${row("Confidence", `${(r.confidence * 100).toFixed(0)}%`)}
    ${row("Generated by", badge(r.generated_by), true)}
    ${row("Recommended fix", r.recommended_fix)}
  `;
}

function formatReadableResponse() {
  const plan = state.responsePlan;
  if (!plan || !plan.actions.length) return `<div class="empty-state">No response plan yet.</div>`;
  return plan.actions.map((a) => row(String(a.type || "unknown").replace(/_/g, " "), badge(a.status), true)).join("");
}

function formatReadableRecovery() {
  const plan = state.recovery;
  if (!plan) return `<div class="empty-state">No recovery plan (only critical incidents get one).</div>`;
  const steps = plan.steps
    .map((s) => row(s.label, `${badge(s.status)}${s.detail ? ` -- ${escapeHtml(s.detail)}` : ""}`, true))
    .join("");
  return `${row("Status", badge(plan.status), true)}${steps}`;
}

function formatReadableDevices() {
  if (!state.devices.length) return `<div class="empty-state">No device data.</div>`;
  return state.devices
    .map((d) => `<div class="mini-card"><div class="label">${escapeHtml(String(d.type || "unknown").replace(/_/g, " "))}</div><div class="value">${escapeHtml(d.display_name)}</div><div class="sub">${badge(d.status)} ${badge(d.mode)}</div></div>`)
    .join("");
}

function formatReadableBenchHealth() {
  if (!state.benchHealth.length) return `<div class="empty-state">No bench health data.</div>`;
  return state.benchHealth
    .map((h) => `<div class="mini-card"><div class="label">Bench ${escapeHtml(h.bench_id)}</div><div class="value">${Number(h.health_score).toFixed(0)} / 100</div><div class="sub">${badge(h.risk_level)}</div></div>`)
    .join("");
}

function renderReadableDetail() {
  const select = document.getElementById("raw-json-select");
  const key = select.value;
  const formatters = {
    incident: formatReadableIncident,
    explanation: formatReadableExplanation,
    root_cause: formatReadableRootCause,
    response: formatReadableResponse,
    recovery: formatReadableRecovery,
    devices: formatReadableDevices,
    bench_health: formatReadableBenchHealth,
  };
  document.getElementById("readable-detail").innerHTML = (formatters[key] || (() => ""))();
}

// -- compact live actions (Authorize/Step Recovery + Feedback) -------------
// The old Demo Control Panel bundled these with Reset/Inject/Run
// Investigation, which only make sense against simulated data. In Live
// mode those are gone (real hardware drives everything), but recovery
// authorization and feedback are real operational actions, not demo
// scaffolding -- they still need a home.

function renderLiveActions() {
  const el = document.getElementById("live-actions");
  if (state.mode !== "live" || !state.currentIncidentId) {
    el.innerHTML = "";
    return;
  }
  const canAuthorize = state.recovery && state.recovery.status === "awaiting_authorization";
  const canStep = state.recovery && state.recovery.status === "in_progress";
  const buttons = [];
  if (canAuthorize) buttons.push(`<button type="button" class="action-btn primary" onclick="actionAuthorizeRecovery()">Authorize Recovery</button>`);
  if (canStep) buttons.push(`<button type="button" class="action-btn primary" onclick="actionStepRecovery()">Step Recovery</button>`);

  el.innerHTML = `
    ${buttons.length ? `<div class="controls" style="margin-bottom:12px">${buttons.join("")}</div>` : ""}
    <form class="form-row" onsubmit="return actionSubmitFeedback(event)">
      <label>Feedback for ${escapeHtml(state.currentIncidentId)}${state.feedback ? " (already submitted)" : ""}:</label>
      <div class="controls">
        <select id="feedback-correct"><option value="true">Recommendation was correct</option><option value="false">Recommendation was wrong</option></select>
      </div>
      <div class="form-row">
        <input type="text" id="feedback-resolution" placeholder="Final resolution notes" />
      </div>
      <button type="submit" class="action-btn">Submit Feedback</button>
    </form>
  `;
}

// -- chat (grounded-in-Jira + LLM-capability answers, on demand only) -------

function renderChatAnchorBar() {
  const el = document.getElementById("chat-anchor");
  if (!el) return;
  if (!state.chatIncidentId) {
    el.innerHTML = "";
    return;
  }
  const followsCurrent = state.chatIncidentId === state.currentIncidentId;
  el.innerHTML = `
    <span class="sub">Chatting about <strong>${escapeHtml(state.chatIncidentId)}</strong>${followsCurrent ? "" : " (not the current incident)"}</span>
    ${!followsCurrent && state.currentIncidentId ? `<button type="button" class="action-btn" id="chat-follow-btn">Switch to current incident (${escapeHtml(state.currentIncidentId)})</button>` : ""}
  `;
  const followBtn = document.getElementById("chat-follow-btn");
  if (followBtn) {
    followBtn.addEventListener("click", () => {
      state.chatIncidentId = state.currentIncidentId;
      refreshAll();
    });
  }
}

function renderChatHistory() {
  const el = document.getElementById("chat-history");
  const chatSection = document.querySelector(".chat-section");
  renderChatAnchorBar();
  if (state.mode === "demo") {
    chatSection.classList.add("disabled");
    el.innerHTML = `<div class="empty-state">Chat needs a live backend -- switch to Live mode.</div>`;
    return;
  }
  chatSection.classList.remove("disabled");
  if (!state.chatIncidentId) {
    el.innerHTML = `<div class="empty-state">No active incident. Inject an anomaly to start a conversation.</div>`;
    return;
  }
  // Preserve scroll position across re-renders (the poll loop calls this
  // every few seconds) UNLESS the user is already scrolled near the
  // bottom, in which case keep following new messages.
  const wasNearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
  const pendingHtml = state.chatPending ? chatPendingMarkup(state.chatPending) : "";
  if (!state.chatHistory.length) {
    el.innerHTML = pendingHtml || `<div class="empty-state">No questions asked yet about ${escapeHtml(state.chatIncidentId)}.</div>`;
    if (wasNearBottom) el.scrollTop = el.scrollHeight;
    return;
  }
  el.innerHTML = state.chatHistory
    .map((t) => {
      const attachment = chatAttachmentMarkup(t);
      if (t.kind === "vision") {
        return `
          <div class="chat-turn">
            <p class="chat-question"><strong>Q:</strong> ${escapeHtml(t.question)}</p>
            ${attachment}
            <div class="chat-answer">
              <div class="chat-answer-label">Vision analysis ${badge(t.generated_by)}</div>
              <p>${escapeHtml(t.grounded_answer)}</p>
            </div>
          </div>`;
      }
      if (t.kind === "smalltalk") {
        // Nothing to ground this in -- the question wasn't about an
        // incident at all, so skip the Jira/RAG citations and the
        // grounded/capability split entirely and just show the plain
        // answer, same as talking to Groq directly.
        return `
          <div class="chat-turn">
            <p class="chat-question"><strong>Q:</strong> ${escapeHtml(t.question)}</p>
            <div class="chat-answer">
              <p>${escapeHtml(t.grounded_answer)}</p>
            </div>
          </div>`;
      }
      const note = t.note ? `<p class="chat-note">${escapeHtml(t.note)}</p>` : "";
      const citations = (t.citations || [])
        .map((c) => `<div class="evidence-item"><span class="sim">${(c.similarity * 100).toFixed(0)}% match</span>[${escapeHtml(c.source)}:${escapeHtml(c.ref_id)}] ${escapeHtml(c.title)}</div>`)
        .join("");
      return `
        <div class="chat-turn">
          <p class="chat-question"><strong>Q:</strong> ${escapeHtml(t.question)}</p>
          ${attachment}
          ${note}
          <div class="chat-answer">
            <div class="chat-answer-label">From similar past incidents (Jira/RAG)</div>
            <p>${escapeHtml(t.grounded_answer)}</p>
            ${citations}
          </div>
          <div class="chat-answer">
            <div class="chat-answer-label">LLM suggestion ${badge(t.generated_by)}</div>
            <p>${escapeHtml(t.capability_answer)}</p>
          </div>
        </div>`;
    })
    .join("") + pendingHtml;
  if (wasNearBottom) el.scrollTop = el.scrollHeight;
}

function chatAttachmentMarkup(turn) {
  if (turn.attachmentThumbnail) {
    return `<img class="chat-thumb" src="${turn.attachmentThumbnail}" alt="Attached image" />`;
  }
  if (turn.attachment_name) {
    return `<span class="chat-attachment-chip">&#128206; ${escapeHtml(turn.attachment_name)}</span>`;
  }
  return "";
}

function chatPendingMarkup(pending) {
  const attachment = chatAttachmentMarkup(pending);
  const label = pending.kind === "vision" ? "&#128269; Analyzing image..." : "&#128269; Analyzing document...";
  return `
    <div class="chat-turn">
      <p class="chat-question"><strong>Q:</strong> ${escapeHtml(pending.question)}</p>
      ${attachment}
      <div class="chat-answer"><p class="sub">${label}</p></div>
    </div>`;
}

async function actionSubmitChat() {
  const input = document.getElementById("chat-input");
  const question = input.value.trim();
  if (!question) return;
  if (!state.chatIncidentId) {
    // Silently no-op-ing here reads as a broken/dead button -- there's
    // nothing subtle happening, so say so instead of leaving the click
    // unexplained.
    showBanner("No active incident to ask about yet -- inject an anomaly to start a conversation.", true);
    return;
  }
  const sendBtn = document.getElementById("chat-send-btn");
  sendBtn.disabled = true;
  const attachment = state.chatAttachment;
  if (attachment) {
    state.chatPending = {
      question,
      kind: attachment.type === "image" ? "vision" : "document",
      attachmentThumbnail: attachment.type === "image" ? attachment.previewDataUrl : null,
      attachment_name: attachment.type === "file" ? attachment.fileName : null,
    };
  }
  // Clear the compose box the moment the question is handed off, not only on
  // success -- the pending bubble above (built from the captured `attachment`
  // var, unaffected by this) keeps showing what was asked, so nothing is lost.
  input.value = "";
  removeChatAttachment();
  renderChatHistory();
  try {
    let turn;
    if (attachment && attachment.type === "image") {
      turn = await postJson("/chat_with_vision", {
        message: question,
        incident_id: state.chatIncidentId,
        image_base64: attachment.base64,
      });
      turn.attachmentThumbnail = attachment.previewDataUrl;
    } else if (attachment && attachment.type === "file") {
      turn = await postJson("/chat_with_vision", {
        message: question,
        incident_id: state.chatIncidentId,
        file_base64: attachment.base64,
        file_name: attachment.fileName,
      });
    } else {
      turn = await postJson(`/api/incidents/${encodeURIComponent(state.chatIncidentId)}/chat`, { question });
    }
    state.chatHistory.push(turn);
    state.chatPending = null;
    renderChatHistory();
    const el = document.getElementById("chat-history");
    el.scrollTop = el.scrollHeight;
  } catch (err) {
    state.chatPending = null;
    renderChatHistory();
    showBanner(`Chat failed: ${err.message}`, true);
  } finally {
    sendBtn.disabled = false;
  }
}

// -- chat attachments: camera capture + file upload -------------------------

function renderChatAttachmentPreview() {
  const preview = document.getElementById("chat-attachment-preview");
  const thumb = document.getElementById("chat-attachment-thumb");
  const filenameEl = document.getElementById("chat-attachment-filename");
  const attachment = state.chatAttachment;
  if (!attachment) {
    preview.hidden = true;
    thumb.hidden = true;
    filenameEl.hidden = true;
    return;
  }
  preview.hidden = false;
  if (attachment.type === "image") {
    thumb.src = attachment.previewDataUrl;
    thumb.hidden = false;
    filenameEl.hidden = true;
  } else {
    filenameEl.textContent = attachment.fileName;
    filenameEl.hidden = false;
    thumb.hidden = true;
  }
}

function removeChatAttachment() {
  state.chatAttachment = null;
  document.getElementById("chat-file-input").value = "";
  renderChatAttachmentPreview();
}

function setChatAttachmentFromDataUrl(dataUrl, type, fileName) {
  const base64 = dataUrl.includes(",") ? dataUrl.split(",", 2)[1] : dataUrl;
  state.chatAttachment = { type, base64, previewDataUrl: dataUrl, fileName: fileName || null };
  renderChatAttachmentPreview();
}

function handleChatFileSelected(event) {
  const file = event.target.files && event.target.files[0];
  if (!file) return;
  const reader = new FileReader();
  reader.onload = () => {
    setChatAttachmentFromDataUrl(String(reader.result), file.type.startsWith("image/") ? "image" : "file", file.name);
  };
  reader.readAsDataURL(file);
}

async function openCameraModal() {
  const modal = document.getElementById("camera-modal");
  const video = document.getElementById("camera-preview");
  try {
    const stream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: { ideal: "environment" } },
      audio: false,
    });
    state.cameraStream = stream;
    video.srcObject = stream;
    modal.hidden = false;
  } catch (err) {
    showBanner(`Camera unavailable: ${err.message}`, true);
  }
}

function closeCameraModal() {
  const modal = document.getElementById("camera-modal");
  const video = document.getElementById("camera-preview");
  if (state.cameraStream) {
    state.cameraStream.getTracks().forEach((track) => track.stop());
    state.cameraStream = null;
  }
  video.srcObject = null;
  modal.hidden = true;
}

function captureCameraPhoto() {
  const video = document.getElementById("camera-preview");
  const canvas = document.getElementById("camera-canvas");
  canvas.width = video.videoWidth || 640;
  canvas.height = video.videoHeight || 480;
  canvas.getContext("2d").drawImage(video, 0, 0, canvas.width, canvas.height);
  const dataUrl = canvas.toDataURL("image/jpeg", 0.85);
  setChatAttachmentFromDataUrl(dataUrl, "image", "camera-capture.jpg");
  closeCameraModal();
}

function setupChatAttachments() {
  document.getElementById("chat-camera-btn").addEventListener("click", openCameraModal);
  document.getElementById("camera-capture-btn").addEventListener("click", captureCameraPhoto);
  document.getElementById("camera-cancel-btn").addEventListener("click", closeCameraModal);
  document.getElementById("chat-upload-btn").addEventListener("click", () => {
    document.getElementById("chat-file-input").click();
  });
  document.getElementById("chat-file-input").addEventListener("change", handleChatFileSelected);
  document.getElementById("chat-attachment-remove").addEventListener("click", removeChatAttachment);
}

// -- past incidents browser (date range -> list -> root cause/feedback) ----
// Deliberately NOT part of the poll-driven render() cycle -- it's an
// explicit search the user triggers, and re-filtering/re-rendering it
// every few seconds behind the user's back would be as disruptive as the
// chat-anchor bug this session already fixed once.

function _isoDateNDaysAgo(days) {
  const d = new Date();
  d.setDate(d.getDate() - (days - 1));
  return d.toISOString().slice(0, 10);
}

function setupPastIncidentsBrowser() {
  const fromInput = document.getElementById("past-from");
  const toInput = document.getElementById("past-to");
  const today = new Date().toISOString().slice(0, 10);
  toInput.value = today;
  fromInput.value = _isoDateNDaysAgo(7);

  document.querySelectorAll(".past-range-picker [data-range]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const days = parseInt(btn.dataset.range, 10);
      fromInput.value = _isoDateNDaysAgo(days);
      toInput.value = today;
      renderPastIncidentList();
    });
  });
  document.getElementById("past-search-btn").addEventListener("click", renderPastIncidentList);

  document.getElementById("view-current-btn").addEventListener("click", () => switchIncidentView("current"));
  document.getElementById("view-past-btn").addEventListener("click", () => switchIncidentView("past"));
}

function switchIncidentView(view) {
  document.getElementById("view-current-btn").classList.toggle("active", view === "current");
  document.getElementById("view-past-btn").classList.toggle("active", view === "past");
  document.getElementById("current-view").style.display = view === "current" ? "" : "none";
  document.getElementById("past-view").style.display = view === "past" ? "" : "none";
  if (view === "past") renderPastIncidentList();
}

function renderPastIncidentList() {
  const from = document.getElementById("past-from").value;
  const to = document.getElementById("past-to").value;
  const listEl = document.getElementById("past-incident-list");
  document.getElementById("past-incident-detail").innerHTML = "";

  if (!from || !to) {
    listEl.innerHTML = `<div class="empty-state">Pick a date range above.</div>`;
    return;
  }
  const fromTs = new Date(from + "T00:00:00Z").getTime();
  const toTs = new Date(to + "T23:59:59Z").getTime();
  const matches = state.incidents
    .filter((i) => {
      const ts = new Date(i.timestamp).getTime();
      return ts >= fromTs && ts <= toTs;
    })
    .sort((a, b) => new Date(b.timestamp) - new Date(a.timestamp));

  if (!matches.length) {
    listEl.innerHTML = `<div class="empty-state">No incidents in that range.</div>`;
    return;
  }
  listEl.innerHTML = matches
    .map(
      (i) => `<button type="button" class="past-incident-row" data-incident-id="${escapeHtml(i.incident_id)}">
        <span><strong>${escapeHtml(i.incident_id)}</strong> -- Bench ${escapeHtml(i.bench_id)} ${badge(i.severity)}</span>
        <span class="sub">${fmtTime(i.timestamp)}</span>
      </button>`
    )
    .join("");
  listEl.querySelectorAll(".past-incident-row").forEach((button) => {
    button.addEventListener("click", () => selectPastIncident(button.dataset.incidentId));
  });
}

async function selectPastIncident(incidentId) {
  document.querySelectorAll(".past-incident-row").forEach((r) => r.classList.remove("selected"));
  // Named rowEl, not row -- `row` is the module-level (label, value) HTML
  // helper used below; a local `const row = <dom element>` here silently
  // shadowed it for the rest of this function, so every `row(...)` call
  // further down was actually calling a DOM element (or null), throwing
  // a TypeError with no try/catch to catch it -- which is exactly why
  // this got stuck on "Loading..." forever with no visible error.
  const rowEl = [...document.querySelectorAll(".past-incident-row")].find(
    (candidate) => candidate.dataset.incidentId === incidentId
  );
  if (rowEl) rowEl.classList.add("selected");

  const detailEl = document.getElementById("past-incident-detail");
  detailEl.innerHTML = `<div class="empty-state">Loading...</div>`;

  try {
    const [rootCause, chatHistory, feedback] = await Promise.all([
      getJson(apiUrl(`/api/incidents/${encodeURIComponent(incidentId)}/root-cause`)),
      getJson(apiUrl(`/api/incidents/${encodeURIComponent(incidentId)}/chat`)),
      getJson(apiUrl(`/api/incidents/${encodeURIComponent(incidentId)}/feedback`)),
    ]);

    const latestTurn = chatHistory && chatHistory.length ? chatHistory[chatHistory.length - 1] : null;
    let rootCauseHtml;
    if (rootCause && rootCause.generated_by !== "pending") {
      rootCauseHtml = `
        <p><strong>${escapeHtml(rootCause.root_cause)}</strong></p>
        ${row("Confidence", `${(rootCause.confidence * 100).toFixed(0)}%`)}
        ${row("Generated by", badge(rootCause.generated_by), true)}
        ${row("Recommended fix", rootCause.recommended_fix)}
      `;
    } else if (latestTurn) {
      rootCauseHtml = `
        <p><strong>${escapeHtml(latestTurn.grounded_answer)}</strong></p>
        ${row("From chat", `"${latestTurn.question}"`)}
        ${row("Generated by", badge(latestTurn.generated_by), true)}
        ${row("LLM suggestion", latestTurn.capability_answer)}
      `;
    } else {
      rootCauseHtml = `<div class="empty-state">This incident was never investigated -- no chat questions were asked about it.</div>`;
    }

    const feedbackHtml = feedback
      ? `${row("Recommendation correct", feedback.recommendation_correct ? "yes" : "no")}${row("Final resolution", feedback.final_resolution)}`
      : `<div class="empty-state">No feedback was submitted for this incident.</div>`;

    detailEl.innerHTML = `
      <h3 style="font-size:0.85rem;margin:0 0 8px 0">Root cause &amp; solution</h3>
      ${rootCauseHtml}
      <h3 style="font-size:0.85rem;margin:16px 0 8px 0">Feedback at the time</h3>
      ${feedbackHtml}
    `;
  } catch (err) {
    console.error("selectPastIncident failed:", err);
    detailEl.innerHTML = `<div class="empty-state">Failed to load this incident: ${escapeHtml(err.message)}</div>`;
  }
}

// -- voice input (Web Speech API, browser-only, no backend involved) --------

function setupVoiceInput() {
  const micBtn = document.getElementById("chat-mic-btn");
  const SpeechRecognitionImpl = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SpeechRecognitionImpl) {
    micBtn.style.display = "none";
    return;
  }
  const recognition = new SpeechRecognitionImpl();
  recognition.continuous = false;
  recognition.interimResults = false;
  recognition.lang = "en-US";

  let listening = false;

  recognition.onresult = (event) => {
    const transcript = event.results[0][0].transcript;
    const input = document.getElementById("chat-input");
    input.value = input.value ? `${input.value} ${transcript}` : transcript;
  };
  recognition.onend = () => {
    listening = false;
    micBtn.classList.remove("recording");
  };
  recognition.onerror = () => {
    listening = false;
    micBtn.classList.remove("recording");
  };

  micBtn.addEventListener("click", () => {
    if (listening) {
      recognition.stop();
      return;
    }
    listening = true;
    micBtn.classList.add("recording");
    recognition.start();
  });
}

// -- live-mode actions (no-ops in demo mode; buttons are hidden there) --------

async function actionReset() {
  await postJson("/api/demo/reset");
  await refreshAll();
}

async function actionInjectSensor() {
  await postJson("/api/demo/inject/sensor", { bench_id: "B3", temperature_c: 41.2, humidity_pct: 38 });
  await refreshAll();
}

async function actionInjectLog() {
  await postJson("/api/demo/inject/log", { bench_id: "B3", event_type: "timeout" });
  await refreshAll();
}

async function actionRun() {
  await postJson("/api/demo/run");
  await refreshAll();
}

async function actionExecuteResponse() {
  await postJson(`/api/incidents/${encodeURIComponent(state.currentIncidentId)}/response/execute`);
  await refreshAll();
}

async function actionStartTestRun() {
  const benchId = state.prediction.selectedBenchId || "B3";
  const pipelineId = `manual-${Math.floor(1000 + Math.random() * 9000)}`;
  await postJson("/api/test-runs", {
    pipeline_id: pipelineId,
    bench_id: benchId,
    test_type: "manual_run",
  });
  await refreshAll();
}

async function actionAuthorizeRecovery() {
  await postJson(`/api/incidents/${encodeURIComponent(state.currentIncidentId)}/recovery/authorize`);
  await refreshAll();
}

async function actionStepRecovery() {
  await postJson(`/api/incidents/${encodeURIComponent(state.currentIncidentId)}/recovery/step`);
  await refreshAll();
}

async function actionSubmitFeedback(evt) {
  evt.preventDefault();
  const correct = document.getElementById("feedback-correct").value === "true";
  const resolution = document.getElementById("feedback-resolution").value || "Resolved via recovery workflow.";
  await postJson(`/api/incidents/${encodeURIComponent(state.currentIncidentId)}/feedback`, {
    recommendation_correct: correct,
    final_resolution: resolution,
    should_store_in_rag: true,
  });
  await refreshAll();
  return false;
}

function inspectPredictionPoint(index, showFocusRing = true) {
  const model = state.prediction.chartModel;
  if (!model || !model.points.length) return;
  const safeIndex = Math.max(0, Math.min(model.points.length - 1, Number(index) || 0));
  state.prediction.inspectedPointIndex = safeIndex;
  const point = model.points[safeIndex];
  setPredictionInspectionText(predictionPointDescription(point));
  const svg = document.getElementById("prediction-chart");
  const previousRing = svg.querySelector(".prediction-focus-ring");
  if (previousRing) previousRing.remove();
  if (showFocusRing) {
    svg.append(
      createSvgElement("circle", {
        class: "prediction-focus-ring",
        cx: point.x,
        cy: point.y,
        r: 9,
        "aria-hidden": "true",
      })
    );
  }
}

function inspectPredictionAtClientX(clientX, showFocusRing) {
  const svg = document.getElementById("prediction-chart");
  const model = state.prediction.chartModel;
  if (!model || !model.points.length) return;
  const bounds = svg.getBoundingClientRect();
  if (!bounds.width) return;
  const viewBoxX = ((clientX - bounds.left) / bounds.width) * model.width;
  let nearestIndex = 0;
  let nearestDistance = Infinity;
  model.points.forEach((point, index) => {
    const distance = Math.abs(point.x - viewBoxX);
    if (distance < nearestDistance) {
      nearestDistance = distance;
      nearestIndex = index;
    }
  });
  inspectPredictionPoint(nearestIndex, showFocusRing);
}

async function refreshPredictionFromControl() {
  state.prediction.error = null;
  if (state.mode === "live") {
    try {
      await loadLivePrediction();
    } catch (error) {
      state.prediction.error = error && error.message ? error.message : "Prediction data is unavailable.";
    }
  }
  renderPrediction();
}

function setupPredictionBoard() {
  document.getElementById("prediction-bench-select").addEventListener("change", (event) => {
    state.prediction.selectedBenchId = event.target.value;
    state.prediction.selectedTestRunId = null;
    state.prediction.inspectedPointIndex = null;
    refreshPredictionFromControl();
  });
  document.getElementById("prediction-test-select").addEventListener("change", (event) => {
    state.prediction.selectedTestRunId = event.target.value || null;
    state.prediction.inspectedPointIndex = null;
    refreshPredictionFromControl();
  });
  document.querySelectorAll("[data-prediction-window]").forEach((button) => {
    button.addEventListener("click", () => {
      state.prediction.windowMinutes = Number(button.dataset.predictionWindow) || 15;
      state.prediction.inspectedPointIndex = null;
      refreshPredictionFromControl();
    });
  });

  const chart = document.getElementById("prediction-chart");
  chart.addEventListener("pointermove", (event) => {
    if (event.target.closest && event.target.closest(".prediction-event")) return;
    if (event.pointerType === "mouse") inspectPredictionAtClientX(event.clientX, false);
  });
  chart.addEventListener("pointerdown", (event) => {
    if (event.target.closest && event.target.closest(".prediction-event")) return;
    inspectPredictionAtClientX(event.clientX, true);
  });
  chart.addEventListener("keydown", (event) => {
    if (event.target !== chart) return;
    const model = state.prediction.chartModel;
    if (!model || !model.points.length) return;
    let index = state.prediction.inspectedPointIndex == null
      ? model.points.length - 1
      : state.prediction.inspectedPointIndex;
    if (event.key === "ArrowLeft") index -= 1;
    else if (event.key === "ArrowRight") index += 1;
    else if (event.key === "Home") index = 0;
    else if (event.key === "End") index = model.points.length - 1;
    else return;
    event.preventDefault();
    inspectPredictionPoint(index, true);
  });
  window.addEventListener("resize", () => {
    if (predictionResizeHandle) clearTimeout(predictionResizeHandle);
    predictionResizeHandle = setTimeout(() => {
      if (!document.getElementById("prediction-content").hidden) renderPrediction();
    }, 120);
  });
}

// -- floating chat panel open/close + unread badge ---------------------------
// "Unread" has no natural backend signal here (chat is entirely on-demand --
// asking a question requires the panel to already be open, there is no
// server push of unsolicited messages). The badge instead flags when a NEW
// incident starts while the panel is closed: a real, existing piece of
// state worth surfacing rather than a decorative fake counter.

function setupChatPanel() {
  const fabBtn = document.getElementById("chat-fab-btn");
  const badge = document.getElementById("chat-fab-badge");
  const panel = document.getElementById("chat-panel");
  const scrim = document.getElementById("chat-scrim");
  const closeBtn = document.getElementById("chat-close-btn");

  function openChat() {
    panel.classList.add("open");
    scrim.classList.add("open");
    scrim.hidden = false;
    fabBtn.setAttribute("aria-expanded", "true");
    state.chatUnread = 0;
    badge.hidden = true;
    badge.textContent = "0";
    document.getElementById("chat-input").focus({ preventScroll: true });
  }
  function closeChat() {
    panel.classList.remove("open");
    scrim.classList.remove("open");
    fabBtn.setAttribute("aria-expanded", "false");
    setTimeout(() => {
      if (!scrim.classList.contains("open")) scrim.hidden = true;
    }, 250);
  }
  fabBtn.addEventListener("click", () => (panel.classList.contains("open") ? closeChat() : openChat()));
  closeBtn.addEventListener("click", closeChat);
  scrim.addEventListener("click", closeChat);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && panel.classList.contains("open")) closeChat();
  });
}

function notifyNewIncidentIfChatClosed() {
  const panel = document.getElementById("chat-panel");
  const badge = document.getElementById("chat-fab-badge");
  if (!panel || !badge) return;
  if (!state.currentIncidentId || state.currentIncidentId === state.lastNotifiedIncidentId) return;
  state.lastNotifiedIncidentId = state.currentIncidentId;
  if (panel.classList.contains("open")) return;
  state.chatUnread = (state.chatUnread || 0) + 1;
  badge.textContent = String(state.chatUnread);
  badge.hidden = false;
}

// -- boot -----------------------------------------------------------------------

const _demoModeBtn = document.getElementById("mode-demo-btn");
if (_demoModeBtn) _demoModeBtn.addEventListener("click", () => setMode("demo"));
document.getElementById("mode-live-btn").addEventListener("click", () => setMode("live"));
setupThemeToggle();
document.getElementById("raw-json-select").addEventListener("change", renderReadableDetail);

// Chat input/send/mic are wired once here, NOT inside a render function --
// render() (and renderChatHistory() within it) runs on every poll tick
// (config.js pollIntervalMs), and re-wiring or replacing this input's
// innerHTML on every tick would wipe out whatever the user is mid-typing.
document.getElementById("chat-send-btn").addEventListener("click", actionSubmitChat);
document.getElementById("chat-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    actionSubmitChat();
  }
});
setupVoiceInput();
setupChatAttachments();
setupPastIncidentsBrowser();
setupPredictionBoard();
setupChatPanel();

setMode(state.mode);
