"""LLMClient must never let a live-provider problem break the pipeline:
a missing key or an unreachable endpoint falls back to the deterministic
mock, not an exception."""

from __future__ import annotations

from app.config import Settings
from app.contracts import IncidentEvent, IncidentExplanation, Severity
from app.integrations.llm_client import LLMClient, MockLLMProvider
from app.rag.faiss_store import SearchHit


def test_missing_api_key_falls_back_to_mock():
    settings = Settings(llm_backend="cirrascale", inference_cloud_api_key="")  # no key configured
    client = LLMClient(settings)

    incident = IncidentEvent(bench_id="B3", severity=Severity.CRITICAL)
    explanation = IncidentExplanation(incident_id=incident.incident_id, summary="test")
    result, provider = client.generate_root_cause(incident, explanation, evidence=[])

    assert provider == "mock"
    assert "root_cause" in result and "confidence" in result and "recommended_fix" in result


def test_groq_missing_api_key_falls_back_to_mock():
    settings = Settings(llm_backend="groq", groq_api_key="")  # no key configured
    client = LLMClient(settings)

    incident = IncidentEvent(bench_id="B3", severity=Severity.CRITICAL)
    explanation = IncidentExplanation(incident_id=incident.incident_id, summary="test")
    result, provider = client.generate_root_cause(incident, explanation, evidence=[])

    assert provider == "mock"
    assert "root_cause" in result and "confidence" in result and "recommended_fix" in result


def test_npu_backend_is_not_implemented_and_falls_back_to_mock():
    settings = Settings(llm_backend="npu")
    client = LLMClient(settings)

    incident = IncidentEvent(bench_id="B3", severity=Severity.CRITICAL)
    explanation = IncidentExplanation(incident_id=incident.incident_id, summary="test")
    result, provider = client.generate_root_cause(incident, explanation, evidence=[])

    assert provider == "mock"


def test_mock_provider_grounds_its_answer_in_the_top_hit():
    provider = MockLLMProvider()
    incident = IncidentEvent(bench_id="B3", severity=Severity.CRITICAL)
    explanation = IncidentExplanation(incident_id=incident.incident_id, summary="test")
    hit = SearchHit(record={"id": "LAB-001", "source": "ticket", "root_cause": "Fan died", "resolution": "Replaced fan"}, similarity=0.75)

    result = provider.generate_root_cause(incident, explanation, [hit])

    assert result["root_cause"] == "Fan died"
    assert "LAB-001" in result["recommended_fix"]
    assert result["confidence"] == 0.75


def test_mock_provider_chat_grounds_in_top_hit():
    provider = MockLLMProvider()
    incident = IncidentEvent(bench_id="B3", severity=Severity.CRITICAL)
    explanation = IncidentExplanation(incident_id=incident.incident_id, summary="test")
    hit = SearchHit(
        record={"id": "LAB-001", "source": "ticket", "title": "Fan failure", "root_cause": "Fan died", "resolution": "Replaced fan"},
        similarity=0.75,
    )

    result = provider.answer_chat("why is it overheating?", incident, explanation, root_cause=None, evidence=[hit])

    assert "grounded_answer" in result and "capability_answer" in result
    assert "Fan died" in result["grounded_answer"]
    assert "LAB-001" in result["grounded_answer"]
    assert result["capability_answer"]  # non-empty, distinct suggestion
    assert result["grounded_answer"] != result["capability_answer"]


def test_chat_answer_via_llm_client_falls_back_to_mock_without_key():
    settings = Settings(llm_backend="cirrascale", inference_cloud_api_key="")
    client = LLMClient(settings)

    incident = IncidentEvent(bench_id="B3", severity=Severity.CRITICAL)
    explanation = IncidentExplanation(incident_id=incident.incident_id, summary="test")
    result, provider = client.answer_chat("why?", incident, explanation, root_cause=None, evidence=[])

    assert provider == "mock"
    assert "grounded_answer" in result and "capability_answer" in result
