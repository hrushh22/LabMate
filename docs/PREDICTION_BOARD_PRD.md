# LabMate Live Test Success Probability Board

**Document type:** Product Requirements Document  
**Status:** Draft for implementation  
**Date:** 2026-08-06  
**Branch:** `jusung/prediction-board-plan`  
**Owners:** LabMate team  

## 1. Summary

Add a Live Test Success Probability panel to the LabMate dashboard. The panel estimates the likelihood that an active test or pipeline run will pass and plots how that estimate changes as real-time sensor readings, digital test events, incident state, and recovery activity arrive.

On desktop, the panel must appear directly next to Distributed AI Device Roles in a shared overview row. Device Roles receives approximately 40% of the row width and the prediction panel approximately 60%. On narrow screens, the panels stack with Device Roles first.

The prediction is separate from Bench Health:

- **Bench Health** answers: "Is this bench operationally healthy now?"
- **Test Success Probability** answers: "How likely is the active test to pass, given the evidence available now?"

## 2. Problem

LabMate currently reports live sensor values, detects incidents, and presents a heuristic Bench Health score. Engineers can see that temperature or humidity is abnormal, but they cannot see how those conditions are changing the likely outcome of an active test.

The dashboard needs a forward-looking view that:

1. Updates while a test is running.
2. Shows whether pass likelihood is improving or deteriorating.
3. Explains the strongest factors affecting the estimate.
4. Marks important sensor, log, incident, and recovery events on the same timeline.
5. Distinguishes a calibrated probability from an early heuristic estimate.

## 3. Goals

- Show a current 0-100% success estimate for the selected bench and active test.
- Plot prediction history on a live time-series graph.
- Update the panel within 2.5 seconds of a relevant sensor, log, incident, or recovery event.
- Explain the most important positive and negative prediction drivers.
- Provide data freshness and model-confidence information.
- Record structured test outcomes so predictions can be validated and calibrated.
- Work in both Live mode and deterministic Demo mode.
- Preserve the current static, no-build-step dashboard architecture.
- Remain readable and usable on desktop, tablet, and phone screens.

## 4. Non-goals

- Replacing the existing Bench Health service.
- Automatically authorizing or executing recovery based only on a prediction.
- Using an LLM to calculate the numeric probability.
- Claiming statistical calibration before sufficient labeled pass/fail data exists.
- Building a new frontend framework or requiring a JavaScript build pipeline.
- Sending live backend data to GitHub Pages when no backend is connected.

## 5. Users and primary use cases

### Lab engineer

- Watches an active test and sees pass likelihood decline as temperature rises.
- Identifies the largest contributing factors without reading raw logs.
- Determines whether a recovery action is improving the outlook.

### Demo operator or judge

- Sees the Bench B3 overheating story progress from healthy to high risk.
- Understands the relationship between physical telemetry and the expected digital outcome.
- Can run the same deterministic narrative without hardware or credentials.

### System maintainer

- Compares predicted probability with actual pass/fail outcomes.
- Detects stale inputs, uncalibrated predictions, and model degradation.

## 6. User experience and placement

### 6.1 Dashboard structure

The dashboard order must be:

1. Top Status, full width.
2. Overview row, full width:
   - Distributed AI Device Roles panel.
   - Live Test Success Probability panel.
3. Bench Health, full width.
4. Live Sensor Readings and the remaining incident panels.

The overview row must use explicit layout rules so automatic grid placement cannot separate the two panels.

### 6.2 Desktop layout

- Device Roles: approximately 40% width.
- Prediction panel: approximately 60% width.
- Minimum graph width: 480 CSS pixels when displayed side by side.
- Both panels should align at the top. Equal height is preferred but must not cause clipping or excessive empty space.

### 6.3 Responsive layout

- At wide desktop sizes, show the 40/60 side-by-side layout.
- At intermediate sizes, use equal columns only while the graph remains readable.
- When either panel would become narrower than its useful minimum width, stack the panels.
- At 640 CSS pixels and below, always stack Device Roles above the prediction panel.
- The page must not gain horizontal scrolling.

### 6.4 Panel contents

The panel must contain:

1. Title: **Live Test Success Probability**.
2. Live, stale, completed, or collecting-data state.
3. Bench selector.
4. Active pipeline/test selector when more than one is available.
5. Current estimated probability.
6. Change in percentage points over the visible window.
7. One time-series graph.
8. The strongest positive and negative drivers.
9. Model confidence, sample count, and last-updated time.

The overview panel must remain compact. Full diagnostic explanations belong in a drill-down view or accessible tooltip, not in permanent secondary cards.

## 7. Graph requirements

- Y-axis: 0% to 100%.
- X-axis: time.
- Default window: last 15 minutes.
- Supported windows: 5 minutes, 15 minutes, and 1 hour.
- Primary line: estimated test success probability.
- Optional confidence band: lower and upper probability bounds when available.
- Reference bands or lines:
  - 80-100%: likely to pass.
  - 60-79%: watch.
  - Below 60%: high risk.
- Event markers:
  - Sensor threshold crossed.
  - Pipeline warning or failure.
  - Incident opened or closed.
  - Recovery started or completed.
  - Actual test pass or fail.
- Hover, focus, or tap must expose timestamp, probability, confidence, and event details.
- The graph must be rendered with repository-native HTML/SVG/canvas code or another no-build solution. It must not depend on a network CDN at runtime.
- Keep a bounded client-side point history and downsample older points when necessary.

## 8. Product terminology and probability integrity

Before the model is calibrated against actual test outcomes, the UI must display **Estimated success likelihood** near the numeric value and expose an `uncalibrated` model status.

The product may present the value simply as **Test success probability** only after validation demonstrates that predicted probability ranges correspond reasonably to observed outcomes.

Agent 1 correlation confidence and root-cause confidence must never be substituted for test success probability. They describe different questions.

## 9. Data requirements

### 9.1 Test run record

Add a structured test-run contract with at least:

```text
test_run_id
pipeline_id
bench_id
test_type
started_at
completed_at
status: queued | running | completed | aborted
outcome: passed | failed | unknown
duration_seconds
metadata
```

Both passed and failed runs must be recorded. Failure-only incident data is not sufficient to calculate or validate success probability.

### 9.2 Prediction record

Add a prediction contract with at least:

```text
prediction_id
test_run_id
pipeline_id
bench_id
success_probability
confidence_lower
confidence_upper
model_confidence
model_status: uncalibrated | calibrated
contributing_factors
sample_count
prediction_horizon
generated_at
```

### 9.3 Prediction factor

Each factor must include:

```text
name
display_name
observed_value
impact_percentage_points
direction: positive | negative | neutral
reason
```

### 9.4 Input features

The baseline service should support:

- Latest temperature and humidity.
- Temperature and humidity slopes over rolling windows.
- Distance from configured warning and critical thresholds.
- Sensor freshness and device status.
- Motion state when relevant to the test type.
- Active pipeline warnings and failure events.
- Open incident severity.
- Recovery state and recent failed recovery.
- Recent test outcomes for the same bench and test type.
- Repeated physical/digital correlation.
- Recurring root-cause and maintenance indicators when available.

## 10. Prediction service

Create a dedicated prediction service. It must not be embedded in frontend JavaScript or folded into Bench Health.

Responsibilities:

1. Maintain or retrieve rolling input windows.
2. Calculate a prediction when relevant inputs change.
3. Produce human-readable contributing factors.
4. Persist current and historical prediction points.
5. Publish prediction updates to live dashboard clients.
6. Associate predictions with the correct test run, pipeline, and bench.
7. Record the actual result for later validation.

### Baseline approach

The MVP may use a deterministic and explainable weighted model. Its output must be marked uncalibrated. All feature weights and thresholds must be centralized, documented, and covered by tests.

### Calibrated approach

After sufficient structured outcomes exist, replace or calibrate the baseline with a supervised probabilistic model. Calibration should be measured using reliability bins and a proper scoring rule such as Brier score.

The numerical prediction must remain deterministic for identical inputs and model configuration.

## 11. API requirements

Provide:

```text
GET /api/benches/{bench_id}/prediction
GET /api/benches/{bench_id}/prediction/history?minutes=15
GET /api/predictions/stream
POST /api/test-runs
PATCH /api/test-runs/{test_run_id}
```

### Current prediction

Returns the most recent prediction for a bench and active test. If no test is active, return a clear no-active-test response rather than inventing a probability.

### Prediction history

Returns time-ordered points for the selected window. The endpoint must enforce a bounded maximum response size.

### Live stream

- Use Server-Sent Events, consistent with the existing sensor stream.
- Emit an event when a prediction changes or its relevant context changes.
- Include a monotonically increasing event identifier or generated timestamp for ordering.
- Send enough information for the panel to update without refetching the whole dashboard.
- Support automatic browser reconnection.

## 12. Real-time behavior

- A prediction should be refreshed after a relevant sensor reading, log event, incident transition, recovery transition, or test outcome.
- Target end-to-end update latency: no more than 2.5 seconds under normal local operation.
- The frontend should update only the prediction panel rather than rerendering unrelated dashboard sections.
- Mark the panel stale when no prediction or heartbeat arrives for 10 seconds.
- On stream failure, preserve the last value, mark it stale, and retry without switching the entire dashboard into Demo mode.
- Ignore out-of-order prediction events.

## 13. UI states

### Collecting data

Show **Collecting readings...** and do not display a fabricated percentage.

### No active test

Show **Waiting for an active test**. The most recent completed test may be available through history but must not appear live.

### Live

Show the current estimate, change, graph, drivers, confidence, and freshness.

### Stale

Freeze the last graph point and clearly display how old the data is.

### Completed

Mark the actual outcome on the graph and retain the final pre-outcome prediction for validation.

### Error

Show a concise panel-local error without breaking Device Roles or the rest of the dashboard.

## 14. Demo mode

Add deterministic static data for the Bench B3 overheating and pipeline-timeout story:

1. Test begins with a high success estimate.
2. Temperature starts rising.
3. Probability trends downward.
4. Pipeline timeout or warning creates a visible event marker.
5. Recovery begins and probability improves as temperature falls.
6. The rerun passes and the actual outcome is marked.

Demo mode must require no backend, credentials, model, or hardware.

## 15. Accessibility

- Provide a text alternative summarizing the current value, direction, time window, and major drivers.
- Do not rely on color alone for risk bands or event types.
- Ensure selectors and chart inspection are keyboard accessible.
- Maintain readable contrast in the existing dark theme.
- Use descriptive labels for percentages, deltas, timestamps, and confidence.
- Respect reduced-motion preferences.

## 16. Observability and validation

Log at least:

- Prediction generation latency.
- Input data age.
- Model version and status.
- Prediction value and test-run association.
- Stream connection and delivery errors.
- Final prediction versus actual outcome.

Provide offline evaluation output grouped by probability range, including sample count and observed pass rate. Never report calibration quality without sample sizes.

## 17. Security and privacy

- Do not include raw secrets or credentials in prediction factors or stream payloads.
- Treat raw log lines as untrusted text before rendering.
- Preserve the repository's mock-first configuration and secret handling.
- Do not call an external service to generate predictions unless separately approved and configured.

## 18. Testing requirements

### Unit tests

- Healthy stable readings produce a higher estimate than overheating readings.
- Rising temperature reduces the estimate even before a threshold incident fires.
- Failure logs reduce the estimate.
- Successful recovery improves the estimate.
- Identical inputs produce identical output.
- Probability is clamped to 0-1.
- Drivers and their directions match the calculation.
- Stale or missing inputs reduce confidence or produce collecting-data state.

### API tests

- Current prediction response.
- No-active-test response.
- Time-ordered bounded history.
- SSE event shape and ordering.
- Structured test-run creation and outcome update.

### Frontend tests or checks

- Device Roles and prediction panel remain adjacent at desktop width.
- Panels stack correctly on narrow screens.
- Graph updates without full-page rerender.
- Live, stale, collecting, completed, and error states render correctly.
- Keyboard and text-alternative behavior works.

### End-to-end test

Run the deterministic B3 scenario and assert that probability falls during overheating, reacts to the digital failure, improves during recovery, and records the actual final outcome.

## 19. Acceptance criteria

The feature is complete when:

1. Device Roles and the prediction panel share the explicit overview row on desktop.
2. The layout stacks cleanly on mobile without horizontal overflow.
3. The panel shows the selected bench, test, current estimate, graph, drivers, confidence, and freshness.
4. Prediction updates arrive within 2.5 seconds of relevant local input changes.
5. The graph supports 5-minute, 15-minute, and 1-hour views.
6. Stale, collecting-data, no-active-test, completed, and error states are handled.
7. Actual pass/fail outcomes are recorded and displayed on the timeline.
8. Demo mode tells the complete deterministic story without a backend.
9. The baseline is labeled uncalibrated until validation supports probability language.
10. Existing Bench Health, sensor streaming, incident, chat, and recovery behavior remains functional.
11. New unit, API, frontend, and end-to-end tests pass.
12. Documentation explains the difference between Bench Health and Test Success Probability.

## 20. Delivery phases

### Phase 1: Contracts and data foundation

- Add test-run, prediction, and factor contracts.
- Persist structured pass and fail outcomes.
- Add prediction-history storage.

### Phase 2: Explainable baseline

- Implement the deterministic prediction service.
- Add unit tests and driver explanations.
- Mark outputs uncalibrated.

### Phase 3: API and real-time delivery

- Add current, history, test-run, and SSE endpoints.
- Integrate prediction refresh with sensor/log/incident/recovery events.

### Phase 4: Dashboard panel

- Create the explicit Device Roles and Prediction overview row.
- Implement the graph, selectors, states, accessibility, and responsive behavior.

### Phase 5: Demo and end-to-end validation

- Add deterministic demo prediction history.
- Add the B3 end-to-end prediction test.
- Verify existing dashboard behavior has not regressed.

### Phase 6: Calibration

- Collect representative real outcomes.
- Evaluate reliability and Brier score.
- Calibrate or replace the baseline model.
- Approve removal of the uncalibrated label only when supported by evidence.

## 21. Open decisions

- How is an active test run identified from the real CI/test system?
- Which test types need independent models or thresholds?
- How many labeled outcomes are required before calibrated language is approved?
- Should prediction history persist indefinitely or follow a retention limit?
- Should users be able to inspect all contributing factors in a drill-down view?
- What operational action, if any, should be suggested at specific probability thresholds?

