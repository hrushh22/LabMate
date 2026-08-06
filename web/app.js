// LabMate dashboard -- vanilla JS, no build step, no framework.
//
// Two data sources behind one render pipeline: `loadDemoData()` reads
// static JSON (works on GitHub Pages, no backend); `loadLiveData()`
// calls the local FastAPI backend. Both populate the same `state`
// object, and everything below renders from `state` alone -- the render
// functions never know or care which mode produced the data.

const state = {
  mode: localStorage.getItem("labmate_mode") || window.LABMATE_CONFIG.mode,
  status: null,
  devices: [],
  benchHealth: [],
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
};

let pollHandle = null;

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

async function loadDemoData() {
  const [devices, benchHealth, sensors, logs, incidents, rootCauses, responses, recoveries, timeline] =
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
      getJson(apiUrl(`/api/incidents/${id}/explanation`)),
      getJson(apiUrl(`/api/incidents/${id}/root-cause`)),
      getJson(apiUrl(`/api/incidents/${id}/response`)),
      getJson(apiUrl(`/api/incidents/${id}/recovery`)),
      getJson(apiUrl(`/api/incidents/${id}/feedback`)),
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
  const knownIds = new Set(state.incidents.map((i) => i.incident_id));
  if (state.chatIncidentId === null || !knownIds.has(state.chatIncidentId)) {
    state.chatIncidentId = state.currentIncidentId;
  }
  state.chatHistory = state.chatIncidentId
    ? (await getJson(apiUrl(`/api/incidents/${state.chatIncidentId}/chat`))) || []
    : [];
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
}

function _stopSse() {
  if (_sseSource) { _sseSource.close(); _sseSource = null; }
}

function setMode(mode) {
  state.mode = mode;
  localStorage.setItem("labmate_mode", mode);
  document.getElementById("mode-demo-btn").classList.toggle("active", mode === "demo");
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
  const safe = (text || "unknown").toString().toLowerCase().replace(/\s+/g, "_");
  return `<span class="badge ${safe}">${text}</span>`;
}

function fmtTime(iso) {
  if (!iso) return "--";
  try {
    return new Date(iso).toLocaleTimeString();
  } catch {
    return iso;
  }
}

function render() {
  renderStatus();
  renderDevices();
  renderBenchHealth();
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
}

function renderStatus() {
  const s = state.status || {};
  const backends = s.backends || {};
  const el = document.getElementById("status-summary");
  const rows = Object.entries(backends)
    .map(([k, v]) => `<div class="mini-card"><div class="label">${k.replace(/_/g, " ")}</div><div class="value">${v}</div></div>`)
    .join("");
  el.innerHTML = `<div class="mini-card"><div class="label">Service</div><div class="value">${badge(s.status || "unknown")}</div></div>${rows}`;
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
      <div class="label">${d.type.replace(/_/g, " ")}</div>
      <div class="value">${d.display_name}</div>
      <div class="sub">${badge(d.status)} ${badge(d.mode)}</div>
      <div class="sub">${d.role}</div>
    </div>`
    )
    .join("");
}

function renderBenchHealth() {
  const el = document.getElementById("bench-health");
  if (!state.benchHealth.length) {
    el.innerHTML = `<div class="empty-state">No bench health data.</div>`;
    return;
  }
  // Detailed risk_reasons text intentionally omitted here -- ask the chat
  // for the "why", this card is just the at-a-glance score.
  el.innerHTML = state.benchHealth
    .map(
      (h) => `
    <div class="mini-card">
      <div class="label">Bench ${h.bench_id}</div>
      <div class="value">${h.health_score.toFixed(0)} / 100</div>
      <div class="sub">${badge(h.risk_level)}</div>
    </div>`
    )
    .join("");
}

function renderSensors() {
  const el = document.getElementById("sensor-readings");
  if (!state.sensors.length) {
    el.innerHTML = `<div class="empty-state">No sensor readings yet.</div>`;
    return;
  }
  const rows = state.sensors
    .map(
      (r) => `<tr>
        <td>${r.bench_id}</td>
        <td>${r.temperature_c.toFixed(1)}C</td>
        <td>${r.humidity_pct.toFixed(1)}%</td>
        <td>${r.motion ? "yes" : "no"}</td>
        <td>${fmtTime(r.timestamp)}</td>
      </tr>`
    )
    .join("");
  el.innerHTML = `<table><thead><tr><th>Bench</th><th>Temp</th><th>Humidity</th><th>Motion</th><th>At</th></tr></thead><tbody>${rows}</tbody></table>`;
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
    .map(([k, v]) => `<tr><td>${k.replace(/_/g, " ")}</td><td>${(v * 100).toFixed(0)}%</td></tr>`)
    .join("");
  const evidence = (ex.rag_evidence || []).map(e => `<li>${e}</li>`).join("");
  el.innerHTML = `
    <p><strong>Severity reason:</strong> ${ex.severity_reason || "--"}</p>
    <div class="explain-row">
      <span class="explain-label">Physical signal</span>
      <span>${ex.physical_reason || "none"}</span>
    </div>
    <div class="explain-row">
      <span class="explain-label">Digital signal</span>
      <span>${ex.digital_reason || "none"}</span>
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
    <p><span class="led ${ledColor}"></span><strong>${incident.incident_id}</strong> -- Bench ${incident.bench_id} ${badge(incident.severity)}</p>
    <p class="sub">Correlation confidence: ${(incident.correlation_confidence * 100).toFixed(0)}%</p>
    <pre class="json-view">${JSON.stringify(incident.signals, null, 2)}</pre>
    ${state.explanation ? `<p class="sub">${state.explanation.summary}</p>` : ""}
  `;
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
  el.innerHTML = items.map((step, i) => `<li class="${i === items.length - 1 ? "active" : ""}">${step}</li>`).join("");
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
  return state.chatHistory && state.chatHistory.length ? state.chatHistory[state.chatHistory.length - 1] : null;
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
      <p><strong>${turn.grounded_answer}</strong></p>
      <p class="sub">From chat ("${turn.question}") -- generated by ${badge(turn.generated_by)}</p>
      <p class="sub">LLM suggestion: ${turn.capability_answer}</p>
    `;
    return;
  }
  el.innerHTML = `
    <p><strong>${r.root_cause}</strong></p>
    <p class="sub">Confidence: ${(r.confidence * 100).toFixed(0)}% -- generated by ${badge(r.generated_by)}</p>
    <p class="sub">Recommended fix: ${r.recommended_fix}</p>
  `;
}

function renderSimilar() {
  const el = document.getElementById("similar-incidents");
  let hits = (state.rootCause && state.rootCause.similar_incidents) || [];
  if (!hits.length) {
    const turn = _latestChatTurn();
    hits = (turn && turn.citations) || [];
  }
  if (!hits.length) {
    el.innerHTML = `<div class="empty-state">No similar incidents retrieved.</div>`;
    return;
  }
  el.innerHTML = hits
    .map(
      (h) => `<div class="evidence-item"><span class="sim">${(h.similarity * 100).toFixed(0)}% match</span>
      [${h.source}:${h.ref_id}] ${h.title}<br/><span class="sub">${h.resolution}</span></div>`
    )
    .join("");
}

function renderResponseActions() {
  const el = document.getElementById("response-actions");
  const actions = (state.responsePlan && state.responsePlan.actions) || [];
  if (!actions.length) {
    el.innerHTML = `<li class="empty-state">No response plan yet.</li>`;
    return;
  }
  el.innerHTML = actions
    .map((a) => `<li><span>${a.type.replace(/_/g, " ")}</span> ${badge(a.status)}</li>`)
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
    .map((s) => `<li class="${s.status === "done" ? "active" : ""}">${s.label} ${badge(s.status)}${s.detail ? ` -- ${s.detail}` : ""}</li>`)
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
    <p class="sub">Final resolution: ${f.final_resolution}</p>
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
      <label>Feedback for ${state.currentIncidentId || "(no incident)"}:</label>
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

function row(label, value) {
  return `<div class="explain-row"><span class="explain-label">${label}</span><span>${value}</span></div>`;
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
  return out || `<p class="sub">${JSON.stringify(signals)}</p>`;
}

function formatReadableIncident() {
  const incident = state.incidents.find((i) => i.incident_id === state.currentIncidentId);
  if (!incident) return `<div class="empty-state">No active incident selected.</div>`;
  const ledColor = { critical: "red", failure: "red", warning: "yellow", info: "green" }[incident.severity] || "green";
  return `
    <p><span class="led ${ledColor}"></span><strong>${incident.incident_id}</strong> -- Bench ${incident.bench_id} ${badge(incident.severity)}</p>
    ${row("Detected at", fmtTime(incident.timestamp))}
    ${row("Correlation confidence", `${(incident.correlation_confidence * 100).toFixed(0)}%`)}
    ${formatSignals(incident.signals)}
  `;
}

function formatReadableExplanation() {
  const ex = state.explanation;
  if (!ex) return `<div class="empty-state">No explanation yet.</div>`;
  return `
    <p>${ex.summary || "--"}</p>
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
      <p><strong>${turn.grounded_answer}</strong></p>
      ${row("From chat", `"${turn.question}"`)}
      ${row("Generated by", badge(turn.generated_by))}
      ${row("LLM suggestion", turn.capability_answer)}
    `;
  }
  return `
    <p><strong>${r.root_cause}</strong></p>
    ${row("Confidence", `${(r.confidence * 100).toFixed(0)}%`)}
    ${row("Generated by", badge(r.generated_by))}
    ${row("Recommended fix", r.recommended_fix)}
  `;
}

function formatReadableResponse() {
  const plan = state.responsePlan;
  if (!plan || !plan.actions.length) return `<div class="empty-state">No response plan yet.</div>`;
  return plan.actions.map((a) => row(a.type.replace(/_/g, " "), badge(a.status))).join("");
}

function formatReadableRecovery() {
  const plan = state.recovery;
  if (!plan) return `<div class="empty-state">No recovery plan (only critical incidents get one).</div>`;
  const steps = plan.steps.map((s) => row(s.label, `${badge(s.status)}${s.detail ? ` -- ${s.detail}` : ""}`)).join("");
  return `${row("Status", badge(plan.status))}${steps}`;
}

function formatReadableDevices() {
  if (!state.devices.length) return `<div class="empty-state">No device data.</div>`;
  return state.devices
    .map((d) => `<div class="mini-card"><div class="label">${d.type.replace(/_/g, " ")}</div><div class="value">${d.display_name}</div><div class="sub">${badge(d.status)} ${badge(d.mode)}</div></div>`)
    .join("");
}

function formatReadableBenchHealth() {
  if (!state.benchHealth.length) return `<div class="empty-state">No bench health data.</div>`;
  return state.benchHealth
    .map((h) => `<div class="mini-card"><div class="label">Bench ${h.bench_id}</div><div class="value">${h.health_score.toFixed(0)} / 100</div><div class="sub">${badge(h.risk_level)}</div></div>`)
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
      <label>Feedback for ${state.currentIncidentId}${state.feedback ? " (already submitted)" : ""}:</label>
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
    <span class="sub">Chatting about <strong>${state.chatIncidentId}</strong>${followsCurrent ? "" : " (not the current incident)"}</span>
    ${!followsCurrent && state.currentIncidentId ? `<button type="button" class="action-btn" id="chat-follow-btn">Switch to current incident (${state.currentIncidentId})</button>` : ""}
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
  if (!state.chatHistory.length) {
    el.innerHTML = `<div class="empty-state">No questions asked yet about ${state.chatIncidentId}.</div>`;
    return;
  }
  el.innerHTML = state.chatHistory
    .map((t) => {
      const citations = (t.citations || [])
        .map((c) => `<div class="evidence-item"><span class="sim">${(c.similarity * 100).toFixed(0)}% match</span>[${c.source}:${c.ref_id}] ${c.title}</div>`)
        .join("");
      return `
        <div class="chat-turn">
          <p class="chat-question"><strong>Q:</strong> ${t.question}</p>
          <div class="chat-answer">
            <div class="chat-answer-label">From similar past incidents (Jira/RAG)</div>
            <p>${t.grounded_answer}</p>
            ${citations}
          </div>
          <div class="chat-answer">
            <div class="chat-answer-label">LLM suggestion ${badge(t.generated_by)}</div>
            <p>${t.capability_answer}</p>
          </div>
        </div>`;
    })
    .join("");
  if (wasNearBottom) el.scrollTop = el.scrollHeight;
}

async function actionSubmitChat() {
  const input = document.getElementById("chat-input");
  const question = input.value.trim();
  if (!question || !state.chatIncidentId) return;
  const sendBtn = document.getElementById("chat-send-btn");
  sendBtn.disabled = true;
  try {
    const turn = await postJson(`/api/incidents/${state.chatIncidentId}/chat`, { question });
    state.chatHistory.push(turn);
    input.value = "";
    renderChatHistory();
    const el = document.getElementById("chat-history");
    el.scrollTop = el.scrollHeight;
  } catch (err) {
    showBanner(`Chat failed: ${err.message}`, true);
  } finally {
    sendBtn.disabled = false;
  }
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
      (i) => `<div class="past-incident-row" onclick="selectPastIncident('${i.incident_id}')" id="past-row-${i.incident_id}">
        <span><strong>${i.incident_id}</strong> -- Bench ${i.bench_id} ${badge(i.severity)}</span>
        <span class="sub">${fmtTime(i.timestamp)}</span>
      </div>`
    )
    .join("");
}

async function selectPastIncident(incidentId) {
  document.querySelectorAll(".past-incident-row").forEach((r) => r.classList.remove("selected"));
  // Named rowEl, not row -- `row` is the module-level (label, value) HTML
  // helper used below; a local `const row = <dom element>` here silently
  // shadowed it for the rest of this function, so every `row(...)` call
  // further down was actually calling a DOM element (or null), throwing
  // a TypeError with no try/catch to catch it -- which is exactly why
  // this got stuck on "Loading..." forever with no visible error.
  const rowEl = document.getElementById(`past-row-${incidentId}`);
  if (rowEl) rowEl.classList.add("selected");

  const detailEl = document.getElementById("past-incident-detail");
  detailEl.innerHTML = `<div class="empty-state">Loading...</div>`;

  try {
    const [rootCause, chatHistory, feedback] = await Promise.all([
      getJson(apiUrl(`/api/incidents/${incidentId}/root-cause`)),
      getJson(apiUrl(`/api/incidents/${incidentId}/chat`)),
      getJson(apiUrl(`/api/incidents/${incidentId}/feedback`)),
    ]);

    const latestTurn = chatHistory && chatHistory.length ? chatHistory[chatHistory.length - 1] : null;
    let rootCauseHtml;
    if (rootCause && rootCause.generated_by !== "pending") {
      rootCauseHtml = `
        <p><strong>${rootCause.root_cause}</strong></p>
        ${row("Confidence", `${(rootCause.confidence * 100).toFixed(0)}%`)}
        ${row("Generated by", badge(rootCause.generated_by))}
        ${row("Recommended fix", rootCause.recommended_fix)}
      `;
    } else if (latestTurn) {
      rootCauseHtml = `
        <p><strong>${latestTurn.grounded_answer}</strong></p>
        ${row("From chat", `"${latestTurn.question}"`)}
        ${row("Generated by", badge(latestTurn.generated_by))}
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
    detailEl.innerHTML = `<div class="empty-state">Failed to load this incident: ${err.message}</div>`;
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
  await postJson(`/api/incidents/${state.currentIncidentId}/response/execute`);
  await refreshAll();
}

async function actionAuthorizeRecovery() {
  await postJson(`/api/incidents/${state.currentIncidentId}/recovery/authorize`);
  await refreshAll();
}

async function actionStepRecovery() {
  await postJson(`/api/incidents/${state.currentIncidentId}/recovery/step`);
  await refreshAll();
}

async function actionSubmitFeedback(evt) {
  evt.preventDefault();
  const correct = document.getElementById("feedback-correct").value === "true";
  const resolution = document.getElementById("feedback-resolution").value || "Resolved via recovery workflow.";
  await postJson(`/api/incidents/${state.currentIncidentId}/feedback`, {
    recommendation_correct: correct,
    final_resolution: resolution,
    should_store_in_rag: true,
  });
  await refreshAll();
  return false;
}

// -- boot -----------------------------------------------------------------------

document.getElementById("mode-demo-btn").addEventListener("click", () => setMode("demo"));
document.getElementById("mode-live-btn").addEventListener("click", () => setMode("live"));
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
setupPastIncidentsBrowser();

setMode(state.mode);
