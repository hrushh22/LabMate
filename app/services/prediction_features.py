"""Versioned feature schema shared by prediction training and inference.

Keep this module free of scikit-learn imports.  The data generator, training
script, runtime service, and tests all import the same ordered tuple so a
model cannot silently receive a differently ordered feature row.
"""

from __future__ import annotations

from collections.abc import Mapping
from math import isfinite


FEATURE_SCHEMA_VERSION = "test-success-features-v1"
FEATURE_NAMES = (
    "temperature_c",
    "humidity_pct",
    "motion_flag",
    "temperature_margin_c",
    "humidity_margin_pct",
    "temperature_slope_c_per_minute",
    "recent_failure_flag",
    "recent_timeout_flag",
    "open_incident_count",
    "highest_open_severity",
    "bench_health_fraction",
    "sensor_age_seconds",
)


FEATURE_DISPLAY_NAMES = {
    "temperature_c": "Bench temperature",
    "humidity_pct": "Bench humidity",
    "motion_flag": "Motion detected",
    "temperature_margin_c": "Temperature threshold margin",
    "humidity_margin_pct": "Humidity threshold margin",
    "temperature_slope_c_per_minute": "Temperature trend",
    "recent_failure_flag": "Recent pipeline failure",
    "recent_timeout_flag": "Recent timeout",
    "open_incident_count": "Open incidents",
    "highest_open_severity": "Highest incident severity",
    "bench_health_fraction": "Bench Health",
    "sensor_age_seconds": "Sensor freshness",
}


def ordered_feature_row(snapshot: Mapping[str, object]) -> list[float]:
    """Validate a feature snapshot and return its canonical ordered row."""
    missing = [name for name in FEATURE_NAMES if name not in snapshot]
    extra = sorted(set(snapshot) - set(FEATURE_NAMES))
    if missing or extra:
        details = []
        if missing:
            details.append(f"missing={missing}")
        if extra:
            details.append(f"extra={extra}")
        raise ValueError(f"feature schema mismatch ({', '.join(details)})")

    row: list[float] = []
    for name in FEATURE_NAMES:
        value = snapshot[name]
        if isinstance(value, bool):
            number = float(value)
        elif isinstance(value, (int, float)):
            number = float(value)
        else:
            raise ValueError(f"feature {name!r} must be numeric")
        if not isfinite(number):
            raise ValueError(f"feature {name!r} must be finite")
        row.append(number)
    return row
