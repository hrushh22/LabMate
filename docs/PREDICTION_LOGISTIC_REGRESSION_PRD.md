# LabMate Logistic Regression Test Prediction

**Document type:** Product Requirements Document
**Status:** Implemented
**Date:** 2026-08-06
**Target branch:** `jusung/prediction-logistic-regression`
**Related document:** `docs/PREDICTION_BOARD_PRD.md`

## 1. Summary

Implement the first machine-learning version of LabMate's Live Test Success Probability feature using a scikit-learn logistic regression model.

The model will estimate whether an active test will pass from existing LabMate inputs: temperature, humidity, motion, recent digital failures, open incidents, and Bench Health. Predictions will update through the existing dashboard polling lifecycle, minimizing changes to the current FastAPI, SQLite, and vanilla-JavaScript architecture.

The initial model may be trained on deterministic synthetic test-run data for development and demonstration. Until it is evaluated and calibrated with representative real pass/fail outcomes, the interface must describe its output as **Estimated success likelihood - uncalibrated**.

## 2. Problem

The current Bench Health score uses manually selected incident penalties. It describes operational health but does not learn how telemetry and test conditions relate to actual pass/fail outcomes.

LabMate needs an ML implementation that:

1. Learns feature weights from labeled outcomes.
2. Produces a repeatable pass-likelihood estimate.
3. Runs quickly whenever new telemetry arrives.
4. Fits the current structure with minimal new infrastructure.
5. Clearly communicates when its output is not calibrated on real data.

## 3. Goals

- Use supervised logistic regression instead of hand-assigned probability penalties.
- Produce a 0-1 estimate through `predict_proba()`.
- Reuse `SensorReading`, `LogEvent`, incident, health, orchestrator, and store patterns.
- Keep training and inference local, deterministic, and CPU-friendly.
- Explain the strongest feature contributions.
- Place the graph next to Distributed AI Device Roles.
- Preserve Demo mode and the no-build frontend.
- Allow a future model to replace logistic regression without changing API or UI contracts.

## 4. Non-goals

- Training inside FastAPI requests or sensor ticks.
- Deep learning, LSTMs, transformers, or external model serving.
- Using an LLM to generate the probability.
- Automatically pausing a test or authorizing recovery from the prediction alone.
- Claiming that synthetic validation proves real-world accuracy.
- Replacing Bench Health or Agent 1 correlation confidence.
- Adding a frontend framework or runtime CDN dependency.

## 5. Why logistic regression

Logistic regression is the smallest practical supervised ML model for the current architecture:

- It learns coefficients from labeled pass/fail examples.
- It produces probability-shaped output directly.
- It trains and runs on CPU with low latency.
- Its coefficients support understandable feature contributions.
- Preprocessing and inference can be packaged in one scikit-learn pipeline.
- It requires one primary new dependency: scikit-learn.
- It provides a benchmark for future boosted-tree or temporal models.

It is considered ML here because its parameters are fitted from historical examples and deployed to infer outcomes for unseen test conditions.

## 6. User-facing behavior

The panel must show:

- Selected bench and active pipeline/test.
- Current estimated pass likelihood from 0% to 100%.
- Change in percentage points over the visible window.
- A live time-series graph.
- Strongest positive and negative feature contributions.
- Data freshness.
- Model name and version.
- Model status: `unavailable`, `synthetic_only`, `uncalibrated`, or `calibrated`.

Example:

```text
Estimated success likelihood: 72%
Model: logistic-regression-v1
Status: synthetic-only / uncalibrated
Top negative factors: temperature trend, recent timeout
Updated: 2 seconds ago
```

The UI must not show a separate numerical model-confidence percentage unless a defined and tested confidence method exists. Probability, calibration status, and input-data quality are separate concepts.

## 7. Dashboard placement

Wrap Distributed AI Device Roles and the prediction panel in an explicit overview row:

```text
Top Status - full width

Overview row
|-- Distributed AI Device Roles - approximately 40%
`-- Live Test Success Probability - approximately 60%

Bench Health - full width
Remaining panels
```

At 640 CSS pixels and below, stack the panels with Device Roles first. At intermediate widths, stack them whenever the graph would become narrower than 480 CSS pixels.

## 8. Training data

### 8.1 Required outcome record

Training requires both successful and failed tests. Add a minimal structured record:

```text
test_run_id
pipeline_id
bench_id
test_type
started_at
completed_at
outcome: passed | failed
feature_snapshot
source: synthetic | real
```

`feature_snapshot` must contain only information known at the prediction timestamp. It must not contain events that occurred after that timestamp.

### 8.2 Synthetic development data

Create deterministic synthetic examples covering:

- Stable temperature and successful tests.
- Rising temperature followed by failure.
- High-humidity failures.
- Digital-only failures.
- Physical warnings that still pass.
- Recovery followed by successful rerun.
- Multiple benches and test types.

Synthetic data enables development and a stable demo, but a model trained only on it must use `model_status="synthetic_only"`.

### 8.3 Real data

Append real outcomes without altering historical feature snapshots. Keep synthetic and real records distinguishable so production evaluation can exclude synthetic examples.

## 9. MVP feature schema

Use a fixed, ordered feature schema shared by training and inference:

```text
temperature_c
humidity_pct
motion_flag
temperature_margin_c
humidity_margin_pct
temperature_slope_c_per_minute
recent_failure_flag
recent_timeout_flag
open_incident_count
highest_open_severity
bench_health_fraction
sensor_age_seconds
```

Definitions:

- `temperature_margin_c`: temperature minus the configured warning threshold.
- `humidity_margin_pct`: humidity minus the configured warning threshold.
- `temperature_slope_c_per_minute`: slope from recent readings in a bounded window.
- `recent_failure_flag`: a configured failure occurred within the correlation window.
- `recent_timeout_flag`: a timeout occurred within the correlation window.
- `highest_open_severity`: numeric encoding of none, info, warning, failure, and critical.
- `bench_health_fraction`: current Bench Health divided by 100.
- `sensor_age_seconds`: prediction time minus the latest sensor timestamp.

Store feature order, names, and schema version with the model. Training and inference must fail clearly if schemas differ.

## 10. Model pipeline

Train one scikit-learn pipeline:

```text
StandardScaler
      ->
LogisticRegression
```

Initial configuration:

- L2 regularization.
- Deterministic settings where supported.
- Maximum iterations high enough to converge.
- No automatic class weighting unless validation demonstrates a need.
- One artifact containing preprocessing and estimator.

Runtime inference must use:

```python
probability = model.predict_proba(feature_rows)[0, 1]
```

Inference must not reproduce scaler behavior manually outside the saved pipeline.

## 11. Training workflow

Create `scripts/train_prediction_model.py` to:

1. Load and validate outcome records.
2. Reject missing labels and incompatible schemas.
3. Keep each complete test run in only one data split.
4. Prefer time-based validation when timestamps permit it.
5. Train preprocessing and logistic regression.
6. Calculate discrimination and calibration metrics.
7. Save a versioned model artifact and metadata.
8. Print a reproducible training summary.

The training script must not use credentials or external services.

## 12. Model artifact and metadata

Use a dedicated model path:

```text
app/models/test_success_logistic.joblib
app/models/test_success_logistic.metadata.json
```

Metadata must include:

```text
model_name
model_version
trained_at
training_source
training_sample_count
pass_count
fail_count
feature_schema_version
feature_names
validation_strategy
validation_metrics
scikit_learn_version
model_status
```

Generate the artifact deterministically during setup unless the team explicitly approves committing a reviewed binary artifact. Never silently load a stale artifact with incompatible metadata.

## 13. Prediction service

Create `app/services/prediction_service.py` following existing service patterns.

Responsibilities:

1. Load model and metadata once during orchestrator initialization.
2. Build an ordered feature row from current store data.
3. Validate runtime schema against model metadata.
4. Run `predict_proba()`.
5. Calculate feature contributions.
6. Save latest prediction and bounded history.
7. Return unavailable state when the model is missing or incompatible.

The service must not silently substitute Bench Health or a manual heuristic if ML inference is unavailable.

### Feature contributions

Calculate each logistic contribution in log-odds space:

```text
standardized feature value * learned coefficient
```

Return the highest-magnitude positive and negative contributions with plain-language explanations. Do not describe these as causal effects.

## 14. Runtime integration

Use the smallest safe orchestrator change:

1. Sensor and log sources tick normally.
2. Readings and logs are persisted.
3. Agent 1 detection remains unchanged.
4. Bench Health remains unchanged.
5. PredictionService generates one prediction per affected bench.
6. The prediction is persisted for API retrieval and graph history.

Inference failure must be isolated. It must not stop detection, actuation, recovery, chat, or sensor ingestion.

## 15. API requirements

Reuse the existing Prediction Board endpoints and four-second dashboard refresh:

```text
GET /api/benches/{bench_id}/prediction
GET /api/benches/{bench_id}/prediction/history?minutes=15
```

The current endpoint returns the latest prediction for the selected bench and test. The history endpoint returns time-ordered, bounded graph points. The existing SSE journal remains backward compatible and is retained for lower-latency updates.

## 16. Prediction contract

Add:

```text
prediction_id
bench_id
pipeline_id
success_probability
model_name
model_version
model_status
data_quality_status
contributing_factors
generated_at
```

Each contributing factor includes:

```text
feature_name
display_name
observed_value
contribution
direction
explanation
```

Validate `success_probability` within 0-1.

## 17. Store requirements

Reuse the existing generic SQLite key-value patterns:

- Save latest prediction by bench ID.
- Save history using unique prediction IDs and bench indexing.
- Return history chronologically.
- Apply bounded retention so prediction ticks do not grow the database indefinitely.

Do not introduce another database server or migration framework.

## 18. Frontend requirements

Extend dashboard state and `loadLiveData()` with latest predictions and selected history. The existing four-second polling interval is sufficient for the MVP.

The graph must:

- Use repository-native SVG, canvas, or HTML.
- Avoid network dependencies.
- Plot 0-100% likelihood over time.
- Support 5-minute, 15-minute, and 1-hour windows.
- Show collecting, unavailable, stale, synthetic-only, and live states.
- Preserve the last good value during a temporary request failure.
- Escape untrusted factor or log-derived text before inserting it into HTML.

User bench and time-window selections must survive polling refreshes.

## 19. Probability integrity and calibration

Raw logistic output is not automatically a validated real-world probability.

Required evaluation:

- Brier score.
- Log loss.
- ROC AUC.
- Precision-recall AUC when failures are rare.
- Reliability bins showing predicted range, sample count, and observed pass rate.

Status policy:

- Synthetic-only training: always `synthetic_only` and uncalibrated.
- Initial real-data model: `uncalibrated` until held-out reliability is reviewed.
- `calibrated`: permitted only after an approved validation gate.
- If needed later, add sigmoid or isotonic calibration behind the same service interface.

## 20. Leakage controls

- Never include post-outcome information in a feature snapshot.
- Never split rows from the same test run across training and validation.
- Prefer validation on newer runs than training data.
- Exclude final pass/fail messages from pre-outcome features.
- Prevent long tests with many points from dominating training.
- Keep synthetic and real evaluation results separate.

## 21. Failure handling

- Missing model: show **Prediction model unavailable**.
- Incompatible metadata: reject the artifact and show unavailable.
- Insufficient history: show **Collecting readings...**.
- Stale input: preserve the last value and mark it stale.
- Inference exception: log it and keep LabMate running.
- No active pipeline: show **Waiting for an active test**, unless a bench-level estimate is explicitly labeled.

## 22. Security

- Load artifacts only from configured local paths.
- Do not deserialize user-uploaded model files.
- Do not put secrets or full raw logs in training records or metadata.
- Document model-artifact provenance.
- Escape untrusted dashboard strings.

## 23. Testing

### Training tests

- Training is deterministic for the same dataset and configuration.
- Invalid labels and schemas are rejected.
- Test-run grouping prevents leakage.
- A reloaded artifact produces identical predictions.
- Metadata matches the feature schema.

### Service tests

- Stable conditions produce a higher learned estimate than severe synthetic failure conditions.
- Probability remains within 0-1.
- Feature order is stable.
- Contributions match coefficient direction.
- Missing and incompatible models produce unavailable state.
- Inference failure does not affect other services.
- Prediction history is chronological and bounded.

### API and frontend checks

- Latest predictions return one record per available bench.
- History respects time window and limit.
- Device Roles and prediction panel are adjacent on desktop.
- Panels stack on narrow screens.
- Graph and percentage update from polling.
- User selections survive refreshes.
- Synthetic-only and uncalibrated labels remain visible.
- The panel is keyboard accessible and does not rely on color alone.

### End-to-end test

The deterministic B3 demo must show:

1. High likelihood under stable conditions.
2. Decline as temperature rises.
3. Additional decline after a timeout.
4. Improvement after recovery.
5. Final outcome stored separately from the prediction.

## 24. Acceptance criteria

1. A reproducible script trains a scikit-learn logistic regression pipeline.
2. Coefficients are learned from labeled records; runtime probability penalties are not hand-coded.
3. PredictionService loads the model once and isolates inference failures.
4. Training and inference use the same versioned feature schema.
5. The dashboard displays history next to Distributed AI Device Roles.
6. Existing polling updates the MVP without a new frontend framework.
7. Synthetic-only and uncalibrated status is clearly visible.
8. Top feature contributions are shown without causal claims.
9. Bench Health and Agent 1 confidence remain separate.
10. Existing sensor, incident, recovery, actuation, chat, and Demo behavior remains functional.
11. Training, service, API, frontend, and end-to-end tests pass.
12. Documentation explains training, artifacts, features, validation, and limitations.

## 25. Delivery plan

### Phase 1: Data and contracts

- Add prediction and outcome contracts.
- Add feature-schema definitions.
- Add deterministic synthetic labeled runs.

### Phase 2: Training pipeline

- Add scikit-learn.
- Implement training, grouped validation, metrics, artifact, and metadata generation.

### Phase 3: Runtime inference

- Implement PredictionService.
- Integrate it with orchestrator and store.
- Add latest and history APIs.

### Phase 4: Dashboard

- Create the 40/60 overview row.
- Implement graph, labels, factors, states, and responsive behavior.
- Reuse existing polling.

### Phase 5: Verification

- Add required tests.
- Run the deterministic B3 scenario.
- Verify no regression in existing behavior.

### Phase 6: Real-data calibration

- Collect representative real outcomes.
- Retrain using real data.
- Review reliability and Brier score.
- Add an approved calibration step if required.

## 26. Implementation decisions and remaining gates

Implemented decisions:

- CI/test adapters or operators create and complete real runs through the existing test-run API. Completion stores the last pre-outcome feature snapshot with the result.
- Setup deterministically generates the synthetic dataset when missing and trains the model for the installed scikit-learn version. Version-sensitive binary and metadata artifacts are not committed.
- Prediction points and timeline events are retained at 600 records per bench; API responses use the same bound.
- One shared logistic model remains the MVP until individual test types have enough representative outcomes.

Remaining approval gate:

- `model_status="calibrated"` requires representative held-out real outcomes, reliability/Brier review, and explicit team approval. Synthetic validation can never satisfy this gate.
