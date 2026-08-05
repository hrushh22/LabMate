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
  state.currentIncidentId = state.incidents[0] ? state.incidents[0].incident_id : null;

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
  renderRawJson();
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
  if (!state.devices.length) {
    el.innerHTML = `<div class="empty-state">No device data.</div>`;
    return;
  }
  el.innerHTML = state.devices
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
  el.innerHTML = state.benchHealth
    .map(
      (h) => `
    <div class="mini-card">
      <div class="label">Bench ${h.bench_id}</div>
      <div class="value">${h.health_score.toFixed(0)} / 100</div>
      <div class="sub">${badge(h.risk_level)}</div>
      ${h.risk_reasons.length ? `<div class="sub">${h.risk_reasons.join("; ")}</div>` : ""}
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
    el.innerHTML = `<div class="empty-state">No active incident. Inject an anomaly from the Demo Control Panel below.</div>`;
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

function renderRootCause() {
  const el = document.getElementById("root-cause");
  const r = state.rootCause;
  if (!r) {
    el.innerHTML = `<div class="empty-state">No root-cause report yet.</div>`;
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
  const hits = (state.rootCause && state.rootCause.similar_incidents) || [];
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

function renderRawJson() {
  const select = document.getElementById("raw-json-select");
  const key = select.value;
  const incident = state.incidents.find((i) => i.incident_id === state.currentIncidentId);
  const map = {
    incident,
    explanation: state.explanation,
    root_cause: state.rootCause,
    response: state.responsePlan,
    recovery: state.recovery,
    devices: state.devices,
    bench_health: state.benchHealth,
  };
  document.getElementById("raw-json").textContent = JSON.stringify(map[key] ?? null, null, 2);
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
document.getElementById("raw-json-select").addEventListener("change", renderRawJson);

setMode(state.mode);
