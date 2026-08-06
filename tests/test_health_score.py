"""Bench Health Score: healthy with no history, degrades with incidents,
and recovers once they're resolved."""

from __future__ import annotations

from app.contracts import IncidentEvent, RiskLevel, Severity
from app.services.health_score import HealthScoreService
from app.store.incident_store import IncidentStore


def test_bench_with_no_history_is_perfectly_healthy(tmp_path):
    store = IncidentStore(str(tmp_path / "db.sqlite"))
    service = HealthScoreService(store)

    health = service.recompute("B1")

    assert health.health_score == 100.0
    assert health.risk_level == RiskLevel.HEALTHY
    assert health.risk_reasons == []
    store.close()


def test_critical_incident_drops_score_and_raises_risk(tmp_path):
    store = IncidentStore(str(tmp_path / "db.sqlite"))
    service = HealthScoreService(store)
    store.save_incident(IncidentEvent(bench_id="B3", severity=Severity.CRITICAL))

    health = service.recompute("B3")

    assert health.health_score < 100.0
    assert health.risk_level != RiskLevel.HEALTHY
    assert any("critical" in reason for reason in health.risk_reasons)
    store.close()


def test_single_open_warning_is_not_labeled_healthy(tmp_path):
    """Regression test: a single open WARNING only costs 5 points (100 ->
    95), which the score-only bands would still call "healthy" (>=85).
    The badge must not claim healthy while an incident is actively open
    right now -- that's what the LED already shows, and the two must
    agree."""
    store = IncidentStore(str(tmp_path / "db.sqlite"))
    service = HealthScoreService(store)
    store.save_incident(IncidentEvent(bench_id="B3", severity=Severity.WARNING))

    health = service.recompute("B3")

    assert health.health_score == 95.0
    assert health.risk_level == RiskLevel.WATCH
    store.close()


def test_repeated_root_cause_is_penalized_and_flagged(tmp_path):
    from app.contracts import RootCauseReport

    store = IncidentStore(str(tmp_path / "db.sqlite"))
    service = HealthScoreService(store)

    for _ in range(2):
        incident = IncidentEvent(bench_id="B3", severity=Severity.WARNING)
        store.save_incident(incident)
        store.save_root_cause_report(
            RootCauseReport(incident_id=incident.incident_id, root_cause="Cooling fan degradation", confidence=0.8, recommended_fix="x")
        )

    health = service.recompute("B3")

    assert any("repeated root cause" in reason for reason in health.risk_reasons)
    assert "Cooling fan degradation" in health.recommended_prevention[0] or any(
        "recurring" in rec for rec in health.recommended_prevention
    )
    store.close()


def test_many_criticals_reach_critical_risk_level(tmp_path):
    store = IncidentStore(str(tmp_path / "db.sqlite"))
    service = HealthScoreService(store)
    for _ in range(6):
        store.save_incident(IncidentEvent(bench_id="B3", severity=Severity.CRITICAL))

    health = service.recompute("B3")

    assert health.health_score <= 40
    assert health.risk_level in (RiskLevel.HIGH_RISK, RiskLevel.CRITICAL)
    store.close()


def test_closed_incidents_do_not_penalize_the_live_score(tmp_path):
    """Regression test: the score must reflect what's CURRENTLY wrong, not
    accumulate stale history -- a bench with a rough recent past but zero
    open incidents right now must read back as healthy, matching what the
    live sensor readings and LED actually show."""
    store = IncidentStore(str(tmp_path / "db.sqlite"))
    service = HealthScoreService(store)
    for _ in range(6):
        incident = IncidentEvent(bench_id="B3", severity=Severity.CRITICAL)
        store.save_incident(incident)
        store.mark_incident_closed(incident.incident_id)

    health = service.recompute("B3")

    assert health.health_score == 100.0
    assert health.risk_level == RiskLevel.HEALTHY
    assert health.risk_reasons == []
    store.close()
