"""Agent 2 must retrieve grounded evidence and never hallucinate: the
mock LLM path derives its answer directly from the top retrieved hit,
so this doubles as a check that retrieval quality is good enough to be
useful."""

from __future__ import annotations

from app.agents.agent1_detect import Agent1Detector
from app.agents.agent2_investigate import Agent2Investigator
from app.config import Settings
from app.contracts import LogEvent, SensorReading
from app.integrations.llm_client import LLMClient
from app.rag.faiss_store import VectorIndex, load_seed_incidents
from app.rag.embeddings import get_embedder


def build_investigator(settings: Settings) -> Agent2Investigator:
    index = VectorIndex(get_embedder(settings))
    index.build(load_seed_incidents(settings))
    return Agent2Investigator(settings, index, LLMClient(settings))


def test_overheating_incident_retrieves_fan_degradation_cause(settings):
    detector = Agent1Detector(settings)
    reading = SensorReading(bench_id="B3", temperature_c=41.2, humidity_pct=38, motion=False)
    log = LogEvent(bench_id="B3", pipeline_id="4421", event_type="timeout", raw_log_line="x")
    incident, explanation = detector.detect(reading, [log])

    investigator = build_investigator(settings)
    report = investigator.investigate(incident, explanation)

    assert report.incident_id == incident.incident_id
    assert "fan" in report.root_cause.lower()
    assert 0.0 <= report.confidence <= 1.0
    assert len(report.similar_incidents) == settings.rag_top_k
    assert report.generated_by == "mock"
    # Every similar incident cited must be real, retrieved evidence --
    # not something Agent 2 invented.
    for similar in report.similar_incidents:
        assert similar.source in {"ticket", "runbook"}
        assert 0.0 <= similar.similarity <= 1.0


def test_no_evidence_yields_low_confidence_honest_answer(settings):
    from app.contracts import IncidentEvent, IncidentExplanation, Severity

    investigator = Agent2Investigator(
        settings, VectorIndex(get_embedder(settings)), LLMClient(settings)
    )  # empty, unbuilt index -> no evidence
    incident = IncidentEvent(bench_id="B9", severity=Severity.WARNING)
    explanation = IncidentExplanation(incident_id=incident.incident_id, summary="unrelated gibberish xyzzy")

    report = investigator.investigate(incident, explanation)

    assert report.confidence <= 0.5
    assert report.similar_incidents == []
