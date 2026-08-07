// Pure helpers for the Live Test Success Probability board.
//
// This is intentionally dependency-free and UMD-shaped: the static dashboard
// reads `window.LabMatePrediction`, while Node's built-in test runner can
// `require()` the same file without a bundler or build step.
(function attachPredictionHelpers(root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.LabMatePrediction = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function predictionHelpersFactory() {
  "use strict";

  const HTML_ESCAPES = {
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  };

  function escapeHtml(value) {
    return String(value == null ? "" : value).replace(/[&<>"']/g, (character) => HTML_ESCAPES[character]);
  }

  function clamp(value, minimum, maximum) {
    const numeric = Number(value);
    if (!Number.isFinite(numeric)) return minimum;
    return Math.min(maximum, Math.max(minimum, numeric));
  }

  function toTimestamp(value) {
    if (value instanceof Date) {
      const timestamp = value.getTime();
      return Number.isFinite(timestamp) ? timestamp : null;
    }
    if (typeof value === "number") return Number.isFinite(value) ? value : null;
    if (!value) return null;
    const timestamp = Date.parse(String(value));
    return Number.isFinite(timestamp) ? timestamp : null;
  }

  function predictionTimestamp(prediction) {
    if (!prediction || typeof prediction !== "object") return null;
    return toTimestamp(prediction.generated_at || prediction.timestamp || prediction.created_at);
  }

  function eventTimestamp(event) {
    if (!event || typeof event !== "object") return null;
    return toTimestamp(event.timestamp || event.generated_at || event.created_at);
  }

  function eventOrderKey(payload, lastEventId) {
    const body = payload && typeof payload === "object" ? payload : {};
    const rawSequence = body.sequence ?? body.event_id ?? lastEventId;
    const sequenceText = rawSequence == null ? "" : String(rawSequence).trim();
    const sequence = /^\d+$/.test(sequenceText) ? Number(sequenceText) : null;
    const prediction = body.prediction && typeof body.prediction === "object" ? body.prediction : body;
    const timestamp =
      toTimestamp(body.generated_at || body.timestamp || body.heartbeat_at) ?? predictionTimestamp(prediction);
    return { sequence, timestamp, raw: sequenceText };
  }

  function isNewerOrder(next, previous) {
    if (!previous) return true;
    if (!next) return false;
    if (next.sequence != null && previous.sequence != null) return next.sequence > previous.sequence;
    if (next.timestamp != null && previous.timestamp != null) return next.timestamp > previous.timestamp;
    if (next.sequence != null && previous.sequence == null) return true;
    if (next.timestamp != null && previous.timestamp == null) return true;
    return Boolean(next.raw && next.raw !== previous.raw);
  }

  function predictionKey(prediction) {
    if (!prediction || typeof prediction !== "object") return null;
    if (prediction.prediction_id) return `id:${prediction.prediction_id}`;
    const timestamp = predictionTimestamp(prediction);
    if (timestamp == null) return null;
    return `at:${timestamp}:${prediction.test_run_id || ""}`;
  }

  function mergeHistory(existing, incoming, maximumPoints) {
    const maximum = Math.max(2, Number(maximumPoints) || 720);
    const merged = new Map();
    const additions = Array.isArray(incoming) ? incoming : incoming ? [incoming] : [];
    [...(Array.isArray(existing) ? existing : []), ...additions].forEach((prediction) => {
      const key = predictionKey(prediction);
      if (key && predictionTimestamp(prediction) != null) merged.set(key, prediction);
    });
    return [...merged.values()]
      .sort((left, right) => predictionTimestamp(left) - predictionTimestamp(right))
      .slice(-maximum);
  }

  function filterHistory(points, minutes, anchorMs) {
    const ordered = mergeHistory([], points, Number.MAX_SAFE_INTEGER);
    if (!ordered.length) return [];
    const duration = Math.max(1, Number(minutes) || 15) * 60 * 1000;
    const requestedAnchor = toTimestamp(anchorMs);
    const end = requestedAnchor == null ? predictionTimestamp(ordered[ordered.length - 1]) : requestedAnchor;
    const start = end - duration;
    return ordered.filter((point) => {
      const timestamp = predictionTimestamp(point);
      return timestamp != null && timestamp >= start && timestamp <= end;
    });
  }

  function downsample(points, maximumPoints, protectedTimestamps) {
    const source = Array.isArray(points) ? points : [];
    const maximum = Math.max(2, Number(maximumPoints) || 240);
    if (source.length <= maximum) return source.slice();

    const protectedValues = new Set(
      (protectedTimestamps || []).map(toTimestamp).filter((timestamp) => timestamp != null)
    );
    const keep = new Set([0, source.length - 1]);
    source.forEach((point, index) => {
      if (protectedValues.has(predictionTimestamp(point))) keep.add(index);
    });

    const remaining = Math.max(0, maximum - keep.size);
    if (remaining) {
      const step = (source.length - 1) / (remaining + 1);
      for (let index = 1; index <= remaining; index += 1) keep.add(Math.round(step * index));
    }

    let indexes = [...keep].sort((left, right) => left - right);
    if (indexes.length > maximum) {
      // Preserve both ends and prefer the most recent protected/event points.
      indexes = [indexes[0], ...indexes.slice(1, -1).slice(-(maximum - 2)), indexes[indexes.length - 1]];
    }
    return indexes.map((index) => source[index]);
  }

  function probabilityValue(prediction) {
    if (!prediction || prediction.success_probability == null) return null;
    const value = Number(prediction.success_probability);
    return Number.isFinite(value) ? clamp(value, 0, 1) : null;
  }

  function calculateDelta(points) {
    const usable = (Array.isArray(points) ? points : []).filter((point) => probabilityValue(point) != null);
    if (usable.length < 2) return 0;
    return (probabilityValue(usable[usable.length - 1]) - probabilityValue(usable[0])) * 100;
  }

  function normalizeState(value) {
    return String(value || "").trim().toLowerCase().replace(/_/g, "-");
  }

  function derivePanelState(envelope, options) {
    const response = envelope && typeof envelope === "object" ? envelope : {};
    const settings = options || {};
    if (settings.error) return "error";

    const explicit = normalizeState(response.state);
    if (explicit === "error") return "error";
    if (explicit === "unavailable") return "unavailable";
    if (explicit === "no-active-test" || explicit === "no-active-run") return "no-active-test";
    if (explicit === "completed") return "completed";

    const testRun = response.test_run || null;
    const prediction = response.prediction || null;
    const runStatus = normalizeState(testRun && testRun.status);
    if (runStatus === "completed" || runStatus === "aborted") return "completed";
    if (explicit === "collecting" || ((runStatus === "running" || runStatus === "queued") && !prediction)) {
      return "collecting";
    }
    if (!testRun && !prediction) return explicit === "stale" ? "stale" : "no-active-test";
    if (!prediction) return "collecting";

    const liveState = explicit === "stale" ? "stale" : "live";
    if (settings.mode !== "live" || liveState === "stale") return liveState;
    const now = toTimestamp(settings.nowMs) ?? Date.now();
    const received = toTimestamp(settings.lastReceivedAt);
    const staleAfter = Math.max(1000, Number(settings.staleAfterMs) || 10000);
    if (settings.streamFailed || received == null || now - received > staleAfter) return "stale";
    return "live";
  }

  function formatPercent(value, digits) {
    const numeric = Number(value);
    if (!Number.isFinite(numeric)) return "--";
    const decimals = digits == null ? 0 : Math.max(0, Number(digits) || 0);
    return `${(clamp(numeric, 0, 1) * 100).toFixed(decimals)}%`;
  }

  function formatDelta(value) {
    const numeric = Number(value);
    if (!Number.isFinite(numeric)) return "--";
    if (Math.abs(numeric) < 0.05) return "0.0 pp";
    return `${numeric > 0 ? "+" : ""}${numeric.toFixed(1)} pp`;
  }

  function nearestProbability(points, timestamp) {
    let nearest = null;
    let distance = Infinity;
    points.forEach((point) => {
      const pointTimestamp = predictionTimestamp(point);
      const probability = probabilityValue(point);
      if (pointTimestamp == null || probability == null) return;
      const candidateDistance = Math.abs(pointTimestamp - timestamp);
      if (candidateDistance < distance) {
        distance = candidateDistance;
        nearest = probability;
      }
    });
    return nearest == null ? 0.08 : nearest;
  }

  function buildChartModel(points, events, options) {
    const settings = options || {};
    const width = Math.max(320, Number(settings.width) || 720);
    const height = Math.max(200, Number(settings.height) || 286);
    const margins = { top: 18, right: 18, bottom: 42, left: 48 };
    const plotWidth = width - margins.left - margins.right;
    const plotHeight = height - margins.top - margins.bottom;
    const ordered = mergeHistory([], points, Number.MAX_SAFE_INTEGER);
    const latestPointTimestamp = ordered.length ? predictionTimestamp(ordered[ordered.length - 1]) : null;
    const latestEventTimestamp = (Array.isArray(events) ? events : []).reduce((latest, event) => {
      const timestamp = eventTimestamp(event);
      return timestamp == null ? latest : Math.max(latest, timestamp);
    }, 0) || null;
    // An actual pass/fail is commonly persisted a moment after the final
    // pre-outcome estimate. Anchor completed history on the newest evidence,
    // not just the newest prediction, so the outcome marker remains visible.
    const fallbackEnd = Math.max(latestPointTimestamp || 0, latestEventTimestamp || 0) || Date.now();
    const endMs = toTimestamp(settings.anchorMs) ?? fallbackEnd;
    const minutes = Math.max(1, Number(settings.minutes) || 15);
    const startMs = endMs - minutes * 60 * 1000;
    const visibleEvents = (Array.isArray(events) ? events : [])
      .filter((event) => {
        const timestamp = eventTimestamp(event);
        return timestamp != null && timestamp >= startMs && timestamp <= endMs;
      })
      .sort((left, right) => eventTimestamp(left) - eventTimestamp(right));
    const protectedTimestamps = visibleEvents.map(eventTimestamp);
    const visiblePoints = downsample(
      ordered.filter((point) => {
        const timestamp = predictionTimestamp(point);
        return timestamp != null && timestamp >= startMs && timestamp <= endMs;
      }),
      settings.maxPoints || 240,
      protectedTimestamps
    );

    const xFor = (timestamp) => margins.left + ((timestamp - startMs) / Math.max(1, endMs - startMs)) * plotWidth;
    const yFor = (probability) => margins.top + (1 - clamp(probability, 0, 1)) * plotHeight;
    const mappedPoints = visiblePoints
      .map((point) => {
        const timestamp = predictionTimestamp(point);
        const probability = probabilityValue(point);
        if (timestamp == null || probability == null) return null;
        return {
          x: xFor(timestamp),
          y: yFor(probability),
          timestamp,
          probability,
          confidenceLower:
            point.confidence_lower == null ? null : clamp(Number(point.confidence_lower), 0, 1),
          confidenceUpper:
            point.confidence_upper == null ? null : clamp(Number(point.confidence_upper), 0, 1),
          source: point,
        };
      })
      .filter(Boolean);

    const linePath = mappedPoints
      .map((point, index) => `${index ? "L" : "M"}${point.x.toFixed(2)},${point.y.toFixed(2)}`)
      .join(" ");
    const confidencePoints = mappedPoints.filter(
      (point) => point.confidenceLower != null && point.confidenceUpper != null
    );
    const confidencePath = confidencePoints.length > 1
      ? [
          ...confidencePoints.map(
            (point, index) => `${index ? "L" : "M"}${point.x.toFixed(2)},${yFor(point.confidenceUpper).toFixed(2)}`
          ),
          ...confidencePoints
            .slice()
            .reverse()
            .map((point) => `L${point.x.toFixed(2)},${yFor(point.confidenceLower).toFixed(2)}`),
          "Z",
        ].join(" ")
      : "";

    const mappedEvents = visibleEvents.map((event) => {
      const timestamp = eventTimestamp(event);
      const probability = nearestProbability(visiblePoints, timestamp);
      return { x: xFor(timestamp), y: yFor(probability), timestamp, source: event };
    });

    const riskBands = [
      { key: "likely", label: "Likely to pass", minimum: 0.8, maximum: 1 },
      { key: "watch", label: "Watch", minimum: 0.6, maximum: 0.8 },
      { key: "risk", label: "High risk", minimum: 0, maximum: 0.6 },
    ].map((band) => ({
      ...band,
      x: margins.left,
      y: yFor(band.maximum),
      width: plotWidth,
      height: yFor(band.minimum) - yFor(band.maximum),
    }));
    const yTicks = [0, 0.2, 0.4, 0.6, 0.8, 1].map((value) => ({ value, y: yFor(value) }));
    const xTicks = [0, 0.25, 0.5, 0.75, 1].map((fraction) => ({
      timestamp: startMs + (endMs - startMs) * fraction,
      x: margins.left + plotWidth * fraction,
    }));

    return {
      width,
      height,
      margins,
      plotWidth,
      plotHeight,
      startMs,
      endMs,
      points: mappedPoints,
      events: mappedEvents,
      linePath,
      confidencePath,
      riskBands,
      xTicks,
      yTicks,
    };
  }

  function factorLabel(factor) {
    return String((factor && (factor.display_name || factor.name)) || "unknown factor");
  }

  function buildSummary(input) {
    const data = input || {};
    const state = normalizeState(data.state);
    const bench = data.benchId ? `Bench ${data.benchId}` : "Selected bench";
    if (state === "collecting") return `${bench}: collecting readings; no estimate is available yet.`;
    if (state === "no-active-test") return `${bench}: waiting for an active test.`;
    if (state === "error") return `${bench}: prediction data could not be loaded.`;
    const prediction = data.prediction || null;
    if (!prediction || probabilityValue(prediction) == null) return `${bench}: no estimate is available.`;
    const delta = Number.isFinite(Number(data.delta)) ? Number(data.delta) : calculateDelta(data.points || []);
    const direction = delta > 0.05 ? `up ${Math.abs(delta).toFixed(1)} percentage points` : delta < -0.05
      ? `down ${Math.abs(delta).toFixed(1)} percentage points` : "unchanged";
    const factors = (Array.isArray(prediction.contributing_factors) ? prediction.contributing_factors : []).filter(
      (factor) => {
        const name = String((factor && factor.name) || "").toLowerCase();
        return name !== "baseline" && !(name === "sensor_freshness" && factor.direction === "neutral");
      }
    );
    const negative = factors.find((factor) => factor.direction === "negative");
    const positive = factors.find((factor) => factor.direction === "positive");
    const drivers = [negative && `negative driver: ${factorLabel(negative)}`, positive && `positive driver: ${factorLabel(positive)}`]
      .filter(Boolean)
      .join("; ");
    const status = state === "completed" ? "completed" : state === "stale" ? "stale" : "live";
    return `${bench}: ${status} estimated success likelihood ${formatPercent(probabilityValue(prediction))}, ${direction} over ${data.windowMinutes || 15} minutes${drivers ? `; ${drivers}` : ""}.`;
  }

  return {
    escapeHtml,
    clamp,
    toTimestamp,
    predictionTimestamp,
    eventTimestamp,
    eventOrderKey,
    isNewerOrder,
    mergeHistory,
    filterHistory,
    downsample,
    calculateDelta,
    derivePanelState,
    formatPercent,
    formatDelta,
    buildChartModel,
    buildSummary,
  };
});
