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


# ---------------------------------------------------------------------------
# Regression tests for bug fixes
# ---------------------------------------------------------------------------


def test_bug1_incorrect_feedback_does_not_poison_rag(settings):
    """Bug #1 regression: recommendation_correct=False must never write
    the wrong root cause into the RAG corpus, even when should_store_in_rag=True."""
    store = IncidentStore(settings.db_path)
    index = VectorIndex(get_embedder(settings))
    records_before = load_seed_incidents(settings)
    index.build(records_before)
    service = LearningService(settings, store, index)

    incident = IncidentEvent(bench_id="B3", severity=Severity.CRITICAL)
    store.save_incident(incident)
    store.save_root_cause_report(
        RootCauseReport(
            incident_id=incident.incident_id,
            root_cause="haunted bench -- ghost in the machine",
            confidence=0.9,
            recommended_fix="Call an exorcist",
        )
    )
    # Explicitly flagged incorrect but should_store_in_rag defaults True
    service.submit_feedback(incident.incident_id, recommendation_correct=False, final_resolution="Actually it was a loose cable.")

    records_after = json.loads(open(settings.seed_incidents_path, encoding="utf-8").read())
    # Corpus must be unchanged -- the wrong diagnosis must not be stored
    assert len(records_after) == len(records_before)
    assert not any("haunted" in r.get("root_cause", "") for r in records_after)
    # Index must also be unchanged
    hits = index.search("haunted bench ghost", top_k=1)
    assert not any("haunted" in h.record.get("root_cause", "") for h in hits)
    store.close()


def test_bug2_stale_index_is_rebuilt_when_seed_changes(settings, tmp_path):
    """Bug #2 regression: build_index() must rebuild when seed_incidents.json
    has changed, not silently serve the old persisted index."""
    from app.rag.faiss_store import build_index, _hash_file

    # Build and persist an initial index
    index1 = build_index(settings)
    initial_size = index1.size

    # Mutate the seed file (append a new record)
    import json as _json
    seed_path = settings.seed_incidents_path
    records = _json.loads(open(seed_path, encoding="utf-8").read())
    records.append({
        "id": "STALE-TEST-001",
        "source": "ticket",
        "bench_id": "B9",
        "title": "Stale index test record",
        "text": "unique stale index regression test token xyzzy123",
        "root_cause": "stale index test",
        "resolution": "rebuild the index",
        "tags": ["test"],
    })
    open(seed_path, "w", encoding="utf-8").write(_json.dumps(records))

    # build_index must detect the hash mismatch and rebuild
    index2 = build_index(settings)
    assert index2.size == initial_size + 1, "index must have grown after seed file changed"
    hits = index2.search("unique stale index regression test token xyzzy123", top_k=1)
    assert hits and hits[0].record["id"] == "STALE-TEST-001"
