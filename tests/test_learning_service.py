"""Learning Feedback Loop: submitting feedback persists it, and --
critically -- appends to the *isolated* seed file (never the real
`app/rag/seed_incidents.json`) and makes the new record immediately
retrievable without a restart."""

from __future__ import annotations

import json

from app.contracts import IncidentEvent, IncidentExplanation, RootCauseReport, Severity
from app.rag.embeddings import get_embedder
from app.rag.faiss_store import VectorIndex, load_seed_incidents
from app.services.learning_service import LearningService
from app.store.incident_store import IncidentStore

REAL_SEED_PATH = "app/rag/seed_incidents.json"


def test_feedback_is_stored(settings):
    store = IncidentStore(settings.db_path)
    index = VectorIndex(get_embedder(settings))
    index.build(load_seed_incidents(settings))
    service = LearningService(settings, store, index)

    incident = IncidentEvent(bench_id="B3", severity=Severity.CRITICAL)
    store.save_incident(incident)
    store.save_root_cause_report(
        RootCauseReport(incident_id=incident.incident_id, root_cause="Cooling fan degradation", confidence=0.8, recommended_fix="Replace fan")
    )

    feedback = service.submit_feedback(incident.incident_id, True, "Fan replaced, verified with rerun.")

    assert store.get_feedback(incident.incident_id) == feedback
    store.close()


def test_learning_never_touches_the_real_seed_file(settings):
    before = json.loads(open(REAL_SEED_PATH, encoding="utf-8").read())

    store = IncidentStore(settings.db_path)
    index = VectorIndex(get_embedder(settings))
    index.build(load_seed_incidents(settings))
    service = LearningService(settings, store, index)
    incident = IncidentEvent(bench_id="B3", severity=Severity.CRITICAL)
    store.save_incident(incident)
    store.save_root_cause_report(
        RootCauseReport(incident_id=incident.incident_id, root_cause="Novel root cause for this test", confidence=0.8, recommended_fix="x")
    )
    service.submit_feedback(incident.incident_id, True, "A resolution unique to this test run.")

    after = json.loads(open(REAL_SEED_PATH, encoding="utf-8").read())
    assert before == after, "learning must never mutate the real, checked-in dataset"
    store.close()


def test_learned_incident_is_immediately_retrievable(settings):
    store = IncidentStore(settings.db_path)
    index = VectorIndex(get_embedder(settings))
    index.build(load_seed_incidents(settings))
    service = LearningService(settings, store, index)

    incident = IncidentEvent(bench_id="B3", severity=Severity.CRITICAL)
    store.save_incident(incident)
    store.save_root_cause_report(
        RootCauseReport(
            incident_id=incident.incident_id,
            root_cause="Extremely unusual zebra-striped capacitor failure",
            confidence=0.8,
            recommended_fix="Replace the zebra-striped capacitor",
        )
    )
    service.submit_feedback(
        incident.incident_id, True, "Replaced the zebra-striped capacitor and reran successfully."
    )

    hits = index.search("zebra-striped capacitor failure", top_k=1)
    assert hits
    assert hits[0].record["id"] == f"LEARNED-{incident.incident_id}"

    # And it persisted to the isolated seed file, not the real one.
    records = json.loads(open(settings.seed_incidents_path, encoding="utf-8").read())
    assert any(r["id"] == f"LEARNED-{incident.incident_id}" for r in records)
    store.close()


def test_feedback_without_should_store_in_rag_does_not_append(settings):
    store = IncidentStore(settings.db_path)
    index = VectorIndex(get_embedder(settings))
    records_before = load_seed_incidents(settings)
    index.build(records_before)
    service = LearningService(settings, store, index)

    incident = IncidentEvent(bench_id="B3", severity=Severity.WARNING)
    store.save_incident(incident)
    store.save_root_cause_report(
        RootCauseReport(incident_id=incident.incident_id, root_cause="x", confidence=0.5, recommended_fix="x")
    )
    service.submit_feedback(incident.incident_id, False, "Not stored", should_store_in_rag=False)

    records_after = json.loads(open(settings.seed_incidents_path, encoding="utf-8").read())
    assert len(records_after) == len(records_before)
    store.close()
