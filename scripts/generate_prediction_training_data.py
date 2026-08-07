"""Generate deterministic synthetic labeled runs for the first ML model.

The labels are intentionally synthetic and remain marked as such in every
record.  They make the local demo and training workflow reproducible; they do
not provide evidence of real-world calibration.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.services.prediction_features import FEATURE_NAMES, FEATURE_SCHEMA_VERSION


DEFAULT_OUTPUT = ROOT / "app" / "models" / "test_success_training.json"


def _clamp(value: float, lower: float, upper: float) -> float:
    return max(lower, min(upper, value))


def build_records(count: int = 800, seed: int = 4421) -> list[dict[str, object]]:
    rng = random.Random(seed)
    records: list[dict[str, object]] = []
    origin = datetime(2025, 1, 1, tzinfo=timezone.utc)
    benches = ("B1", "B2", "B3", "B4")
    test_types = ("integration", "firmware", "rf_sweep")

    for index in range(count):
        temperature = _clamp(rng.gauss(30.0, 8.5), 16.0, 60.0)
        humidity = _clamp(rng.gauss(49.0, 15.0), 18.0, 95.0)
        slope = _clamp(rng.gauss(0.08, 0.75), -2.5, 3.2)
        motion = int(rng.random() < 0.14)
        failure = int(rng.random() < 0.18)
        timeout = int(failure and rng.random() < 0.48)
        incident_roll = rng.random()
        incident_count = 0 if incident_roll < 0.68 else 1 if incident_roll < 0.89 else 2 if incident_roll < 0.98 else 3
        severity = 0 if incident_count == 0 else rng.choices((1, 2, 3, 4), weights=(8, 42, 34, 16))[0]
        health = _clamp(
            rng.gauss(0.88, 0.08)
            - 0.09 * incident_count
            - 0.08 * failure
            - max(0.0, temperature - 38.0) / 90.0,
            0.05,
            1.0,
        )
        sensor_age = _clamp(rng.expovariate(1 / 8.0), 0.0, 120.0)

        snapshot = {
            "temperature_c": round(temperature, 4),
            "humidity_pct": round(humidity, 4),
            "motion_flag": motion,
            "temperature_margin_c": round(temperature - 38.0, 4),
            "humidity_margin_pct": round(humidity - 60.0, 4),
            "temperature_slope_c_per_minute": round(slope, 5),
            "recent_failure_flag": failure,
            "recent_timeout_flag": timeout,
            "open_incident_count": incident_count,
            "highest_open_severity": severity,
            "bench_health_fraction": round(health, 5),
            "sensor_age_seconds": round(sensor_age, 4),
        }

        # This formula exists only to create development labels. Runtime code
        # never uses it; deployed coefficients are fitted from the records.
        logit = (
            2.6
            - 0.075 * (temperature - 28.0)
            - 0.020 * (humidity - 45.0)
            - 0.55 * motion
            - 0.72 * slope
            - 1.20 * failure
            - 0.85 * timeout
            - 0.38 * incident_count
            - 0.28 * severity
            + 2.10 * (health - 0.75)
            - 0.007 * sensor_age
        )
        pass_probability = 1.0 / (1.0 + math.exp(-logit))
        outcome = "passed" if rng.random() < pass_probability else "failed"
        started_at = origin + timedelta(hours=index * 3)
        completed_at = started_at + timedelta(minutes=10 + index % 47)
        bench_id = benches[index % len(benches)]
        test_type = test_types[index % len(test_types)]
        records.append(
            {
                "test_run_id": f"SYN-{index + 1:05d}",
                "pipeline_id": f"synthetic-{test_type}-{index + 1:05d}",
                "bench_id": bench_id,
                "test_type": test_type,
                "started_at": started_at.isoformat(),
                "completed_at": completed_at.isoformat(),
                "outcome": outcome,
                "feature_schema_version": FEATURE_SCHEMA_VERSION,
                "feature_snapshot": snapshot,
                "source": "synthetic",
                "scenario": "sampled",
            }
        )

    # Auditable anchors guarantee that every scenario called out in the PRD
    # is present even if the sampled portion changes in a future revision.
    anchors = (
        (
            "stable_success",
            (24.0, 40.0, 0, 0.0, 0, 0, 0, 0, 0.95, 1.0),
            "passed",
        ),
        (
            "rising_temperature_failure",
            (42.0, 42.0, 0, 1.8, 0, 0, 1, 3, 0.52, 2.0),
            "failed",
        ),
        (
            "high_humidity_failure",
            (26.0, 84.0, 0, 0.1, 0, 0, 1, 2, 0.58, 3.0),
            "failed",
        ),
        (
            "digital_only_failure",
            (25.0, 41.0, 0, 0.0, 1, 1, 0, 0, 0.78, 2.0),
            "failed",
        ),
        (
            "physical_warning_pass",
            (39.0, 57.0, 0, 0.2, 0, 0, 1, 2, 0.72, 2.0),
            "passed",
        ),
        (
            "recovery_rerun_success",
            (26.0, 40.0, 0, -1.5, 0, 0, 0, 0, 0.96, 1.0),
            "passed",
        ),
    )
    for index, (scenario, values, outcome) in enumerate(anchors):
        temperature, humidity, motion, slope, failure, timeout, incidents, severity, health, age = values
        records[index]["scenario"] = scenario
        records[index]["outcome"] = outcome
        records[index]["feature_snapshot"] = {
            "temperature_c": temperature,
            "humidity_pct": humidity,
            "motion_flag": motion,
            "temperature_margin_c": temperature - 38.0,
            "humidity_margin_pct": humidity - 60.0,
            "temperature_slope_c_per_minute": slope,
            "recent_failure_flag": failure,
            "recent_timeout_flag": timeout,
            "open_incident_count": incidents,
            "highest_open_severity": severity,
            "bench_health_fraction": health,
            "sensor_age_seconds": age,
        }

    assert tuple(records[0]["feature_snapshot"].keys()) == FEATURE_NAMES
    return records


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--count", type=int, default=800)
    parser.add_argument("--seed", type=int, default=4421)
    args = parser.parse_args()
    if args.count < 100:
        parser.error("--count must be at least 100")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    records = build_records(args.count, args.seed)
    args.output.write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")
    passed = sum(record["outcome"] == "passed" for record in records)
    print(f"Wrote {len(records)} synthetic runs to {args.output}")
    print(f"Outcomes: {passed} passed, {len(records) - passed} failed")


if __name__ == "__main__":
    main()
