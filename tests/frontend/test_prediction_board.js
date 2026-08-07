"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");

const prediction = require("../../web/prediction_board.js");

const BASE = Date.parse("2026-08-06T12:00:00Z");

function point(id, seconds, probability, extra = {}) {
  return {
    prediction_id: id,
    test_run_id: "RUN-B3",
    generated_at: new Date(BASE + seconds * 1000).toISOString(),
    success_probability: probability,
    confidence_lower: Math.max(0, probability - 0.1),
    confidence_upper: Math.min(1, probability + 0.1),
    ...extra,
  };
}

test("escapeHtml neutralizes every HTML-significant character", () => {
  assert.equal(
    prediction.escapeHtml(`<img src=x onerror="alert('x')"> &`),
    "&lt;img src=x onerror=&quot;alert(&#39;x&#39;)&quot;&gt; &amp;"
  );
});

test("history merge is chronological, de-duplicated, and bounded", () => {
  const merged = prediction.mergeHistory(
    [point("P2", 20, 0.7), point("P1", 10, 0.9)],
    [point("P2", 20, 0.65), point("P3", 30, 0.5), point("P4", 40, 0.4)],
    3
  );

  assert.deepEqual(merged.map((item) => item.prediction_id), ["P2", "P3", "P4"]);
  assert.equal(merged[0].success_probability, 0.65);
});

test("5, 15, and 60 minute windows filter against a stable anchor", () => {
  const points = [
    point("P-OLD", -3600, 0.9),
    point("P-14", -14 * 60, 0.75),
    point("P-4", -4 * 60, 0.6),
    point("P-NOW", 0, 0.5),
  ];

  assert.deepEqual(prediction.filterHistory(points, 5, BASE).map((item) => item.prediction_id), ["P-4", "P-NOW"]);
  assert.deepEqual(
    prediction.filterHistory(points, 15, BASE).map((item) => item.prediction_id),
    ["P-14", "P-4", "P-NOW"]
  );
  assert.equal(prediction.filterHistory(points, 60, BASE).length, 4);
});

test("downsampling keeps endpoints and marked event timestamps", () => {
  const points = Array.from({ length: 100 }, (_, index) => point(`P${index}`, index, 0.9 - index / 200));
  const protectedTimestamp = points[73].generated_at;
  const sampled = prediction.downsample(points, 12, [protectedTimestamp]);

  assert.ok(sampled.length <= 12);
  assert.equal(sampled[0].prediction_id, "P0");
  assert.equal(sampled.at(-1).prediction_id, "P99");
  assert.ok(sampled.some((item) => item.prediction_id === "P73"));
});

test("delta is expressed in percentage points", () => {
  assert.equal(prediction.calculateDelta([point("P1", 0, 0.91), point("P2", 10, 0.54)]), -37);
  assert.equal(prediction.calculateDelta([point("P1", 0, 0.91)]), 0);
});

test("panel state covers no-active, collecting, unavailable, live, stale, completed, and error", () => {
  const run = { test_run_id: "RUN-B3", status: "running" };
  const current = { test_run: run, prediction: point("P1", 0, 0.9), state: "live" };

  assert.equal(prediction.derivePanelState({ state: "no_active_test" }), "no-active-test");
  assert.equal(prediction.derivePanelState({ state: "collecting", test_run: run }), "collecting");
  assert.equal(prediction.derivePanelState({ state: "unavailable", test_run: run }), "unavailable");
  assert.equal(
    prediction.derivePanelState(current, { mode: "live", nowMs: BASE + 1000, lastReceivedAt: BASE }),
    "live"
  );
  assert.equal(
    prediction.derivePanelState(current, { mode: "live", nowMs: BASE + 11000, lastReceivedAt: BASE }),
    "stale"
  );
  assert.equal(prediction.derivePanelState({ ...current, test_run: { ...run, status: "completed" } }), "completed");
  assert.equal(prediction.derivePanelState(current, { error: new Error("offline") }), "error");
});

test("stream ordering rejects duplicate and out-of-order events", () => {
  const previous = prediction.eventOrderKey({ sequence: 8, generated_at: "2026-08-06T12:00:08Z" });
  assert.equal(prediction.isNewerOrder(prediction.eventOrderKey({ sequence: 9 }), previous), true);
  assert.equal(prediction.isNewerOrder(prediction.eventOrderKey({ sequence: 8 }), previous), false);
  assert.equal(prediction.isNewerOrder(prediction.eventOrderKey({ sequence: 7 }), previous), false);
});

test("chart model fixes the y-axis at 0-100, includes risk bands, confidence, and event markers", () => {
  const points = [point("P1", -60, 0.9), point("P2", 0, 0.5)];
  const events = [
    {
      event_id: "E1",
      timestamp: new Date(BASE - 30 * 1000).toISOString(),
      event_type: "pipeline_failure",
      label: "Pipeline timeout",
    },
  ];
  const model = prediction.buildChartModel(points, events, { minutes: 5, anchorMs: BASE, width: 720 });

  assert.deepEqual(model.yTicks.map((tick) => tick.value), [0, 0.2, 0.4, 0.6, 0.8, 1]);
  assert.deepEqual(model.riskBands.map((band) => band.label), ["Likely to pass", "Watch", "High risk"]);
  assert.equal(model.events.length, 1);
  assert.match(model.linePath, /^M/);
  assert.match(model.linePath, /C/);
  assert.match(model.confidencePath, /Z$/);
  assert.equal(model.endMs - model.startMs, 5 * 60 * 1000);
});

test("smoothed probability path stays within the observed segment range", () => {
  const points = [
    point("P1", -180, 0.9),
    point("P2", -120, 0.55),
    point("P3", -60, 0.7),
    point("P4", 0, 0.4),
  ];
  const model = prediction.buildChartModel(points, [], { minutes: 5, anchorMs: BASE, width: 720 });
  const plottedCoordinates = [...model.linePath.matchAll(/(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)/g)]
    .map((match) => ({ x: Number(match[1]), y: Number(match[2]) }));

  assert.match(model.linePath, /^M[^C]+C/);
  assert.equal(model.points.length, 4);
  assert.ok(plottedCoordinates.every((item) => item.y >= model.margins.top));
  assert.ok(plottedCoordinates.every((item) => item.y <= model.margins.top + model.plotHeight));
});

test("text alternative describes value, direction, window, and major drivers", () => {
  const current = point("P2", 0, 0.54, {
    contributing_factors: [
      { display_name: "Rising temperature", direction: "negative" },
      { display_name: "Recovery in progress", direction: "positive" },
    ],
  });
  const summary = prediction.buildSummary({
    state: "live",
    benchId: "B3",
    prediction: current,
    points: [point("P1", -60, 0.91), current],
    windowMinutes: 15,
  });

  assert.match(summary, /Bench B3/);
  assert.match(summary, /54%/);
  assert.match(summary, /down 37\.0 percentage points/);
  assert.match(summary, /15 minutes/);
  assert.match(summary, /Rising temperature/);
  assert.match(summary, /Recovery in progress/);
});
