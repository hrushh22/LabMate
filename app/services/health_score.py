"""Bench Health Score -- live per-bench reliability status.

Starts every bench at 100 and subtracts for CURRENTLY OPEN incidents in
the last 7 days (weighted by severity), unresolved critical incidents,
and repeated root causes (a signal that the last fix didn't stick).
Closed/auto-recovered incidents don't count -- this is meant to track
"is something wrong right now", matching the live sensor readings and
LED, not accumulate stale history from incidents that already resolved.
"""

from __future__ import annotations

import re
from collections import Counter

from app.contracts import BenchHealth, RecoveryPlanStatus, RiskLevel, Severity, utcnow
from app.store.incident_store import IncidentStore

_RECENT_WINDOW_SECONDS = 7 * 24 * 3600  # 7 days
_PENALTY = {Severity.CRITICAL: 15.0, Severity.FAILURE: 8.0, Severity.WARNING: 5.0, Severity.INFO: 1.0}
_UNRESOLVED_PENALTY = 10.0
_REPEATED_ROOT_CAUSE_PENALTY = 5.0
_NORMALIZE_RE = re.compile(r"[^a-z0-9 ]+")

# The badge must never read "healthy" while an incident is actively open
# right now -- a single open WARNING only costs 5 points (100 -> 95,
# still >=85 "healthy"), which let the score-only view quietly disagree
# with what the LED is already showing. Each open severity puts a floor
# under the badge, even if the cumulative score alone wouldn't.
_MIN_RISK_FOR_OPEN_SEVERITY = {
    Severity.CRITICAL: RiskLevel.CRITICAL,
    Severity.FAILURE: RiskLevel.HIGH_RISK,
    Severity.WARNING: RiskLevel.WATCH,
    Severity.INFO: RiskLevel.HEALTHY,
}
_RISK_RANK = {RiskLevel.HEALTHY: 0, RiskLevel.WATCH: 1, RiskLevel.HIGH_RISK: 2, RiskLevel.CRITICAL: 3}


def _normalize_root_cause(text: str) -> str:
    """Lowercase + strip punctuation so minor paraphrasing doesn't
    prevent the repeated-root-cause penalty from firing."""
    return _NORMALIZE_RE.sub("", text.lower()).strip()


def _risk_level(score: float) -> RiskLevel:
    if score >= 85:
        return RiskLevel.HEALTHY
    if score >= 65:
        return RiskLevel.WATCH
    if score >= 40:
        return RiskLevel.HIGH_RISK
    return RiskLevel.CRITICAL


class HealthScoreService:
    def __init__(self, store: IncidentStore) -> None:
        self._store = store

    def recompute(self, bench_id: str) -> BenchHealth:
        incidents = self._store.list_incidents(bench_id=bench_id)
        now = utcnow()
        # Only OPEN incidents count toward the live score. A closed incident
        # (manually closed, or auto-recovered once the bench read healthy
        # again) is no longer a current problem -- it shouldn't keep
        # dragging the score down purely because it happened recently, or
        # the badge stops matching what the live readings/LED actually show.
        # One bulk query for closed IDs, not one `is_incident_closed` call
        # per incident -- this runs on nearly every tick once hardware is
        # live, and an N+1 pattern here measurably slows the whole app once
        # a bench accumulates dozens of historical incidents.
        closed_ids = self._store.closed_incident_ids()
        recent = [
            i
            for i in incidents
            if (now - i.timestamp).total_seconds() <= _RECENT_WINDOW_SECONDS
            and i.incident_id not in closed_ids
        ]

        score = 100.0
        reasons: list[str] = []

        counts_by_severity = Counter(i.severity for i in recent)
        for severity, penalty in _PENALTY.items():
            count = counts_by_severity.get(severity, 0)
            if count:
                score -= penalty * count
                reasons.append(f"{count} {severity.value} incident(s) currently open (last 7 days)")

        unresolved = 0
        for incident in recent:
            if incident.severity != Severity.CRITICAL:
                continue
            recovery = self._store.get_recovery_plan(incident.incident_id)
            if recovery is None or recovery.status != RecoveryPlanStatus.SUCCEEDED:
                unresolved += 1
        if unresolved:
            score -= _UNRESOLVED_PENALTY * unresolved
            reasons.append(f"{unresolved} unresolved critical incident(s)")

        root_causes = [
            _normalize_root_cause(report.root_cause)
            for incident in recent
            if (report := self._store.get_root_cause_report(incident.incident_id)) is not None
        ]
        repeated = [rc for rc, count in Counter(root_causes).items() if count >= 2]
        if repeated:
            score -= _REPEATED_ROOT_CAUSE_PENALTY * len(repeated)
            reasons.append(f"repeated root cause(s): {', '.join(repeated)}")

        score = max(0.0, min(100.0, score))
        risk_level = _risk_level(score)

        if recent:
            worst_open_severity = max(recent, key=lambda i: _PENALTY[i.severity]).severity
            floor_level = _MIN_RISK_FOR_OPEN_SEVERITY[worst_open_severity]
            if _RISK_RANK[floor_level] > _RISK_RANK[risk_level]:
                risk_level = floor_level

        recommended: list[str] = []
        if repeated:
            recommended.append("Investigate the recurring root cause for a permanent fix, not just a rerun.")
        if counts_by_severity.get(Severity.CRITICAL):
            recommended.append("Schedule preventive maintenance for this bench.")
        if not recommended:
            recommended.append("No action needed -- keep monitoring.")

        health = BenchHealth(
            bench_id=bench_id,
            health_score=round(score, 1),
            risk_level=risk_level,
            risk_reasons=reasons,
            recommended_prevention=recommended,
        )
        self._store.save_bench_health(health)
        return health

    def recompute_all(self, bench_ids: list[str]) -> list[BenchHealth]:
        return [self.recompute(bench_id) for bench_id in bench_ids]
