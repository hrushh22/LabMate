"""Bench Health Score -- predictive per-bench reliability risk.

Starts every bench at 100 and subtracts for recent incidents (weighted
by severity), unresolved critical incidents, and repeated root causes
(a signal that the last fix didn't stick). This is what turns LabMate
from reactive monitoring into predictive lab operations (PLAN.md,
"Winning Additions").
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
        recent = [i for i in incidents if (now - i.timestamp).total_seconds() <= _RECENT_WINDOW_SECONDS]

        score = 100.0
        reasons: list[str] = []

        counts_by_severity = Counter(i.severity for i in recent)
        for severity, penalty in _PENALTY.items():
            count = counts_by_severity.get(severity, 0)
            if count:
                score -= penalty * count
                reasons.append(f"{count} {severity.value} incident(s) in the last 7 days")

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
