"""ChatService is the only place a real LLM call happens now -- triggered
exclusively by a human asking a question about a specific incident. It must
work even when no investigation has ever run for that incident (Agent 2 is
no longer called automatically), and it must ground its answer in real
retrieved evidence, not invent one."""

from __future__ import annotations

from app.contracts import IncidentEvent, IncidentExplanation, LogEvent, SensorReading, Severity
from app.agents.agent1_detect import Agent1Detector
from app.integrations.llm_client import LLMClient
from app.rag.embeddings import get_embedder
from app.rag.faiss_store import VectorIndex, load_seed_incidents
from app.services.chat_service import ChatService
from app.store.incident_store import IncidentStore


def build_chat_service(settings, store: IncidentStore) -> ChatService:
    index = VectorIndex(get_embedder(settings))
    index.build(load_seed_incidents(settings))
    return ChatService(settings, index, LLMClient(settings), store)


def raise_and_store_b3_incident(settings, store: IncidentStore) -> str:
    detector = Agent1Detector(settings)
    reading = SensorReading(bench_id="B3", temperature_c=41.2, humidity_pct=38, motion=False)
    log = LogEvent(bench_id="B3", pipeline_id="4421", event_type="timeout", raw_log_line="x")
    incident, explanation = detector.detect(reading, [log])
    store.save_incident(incident)
    store.save_explanation(explanation)
    return incident.incident_id


def test_chat_answer_grounded_in_retrieved_evidence(settings):
    store = IncidentStore(settings.db_path)
    incident_id = raise_and_store_b3_incident(settings, store)
    service = build_chat_service(settings, store)

    turn = service.ask(incident_id, "Why is this bench overheating?")

    assert turn.incident_id == incident_id
    assert "fan" in turn.grounded_answer.lower()
    assert turn.capability_answer
    assert len(turn.citations) == settings.rag_top_k
    assert turn.generated_by == "mock"
    store.close()


def test_chat_works_without_root_cause_report_yet(settings):
    """No Agent 2 investigation has ever run for this incident (it isn't
    automatic anymore) -- chat must still work standalone."""
    store = IncidentStore(settings.db_path)
    incident_id = raise_and_store_b3_incident(settings, store)
    assert store.get_root_cause_report(incident_id) is None

    service = build_chat_service(settings, store)
    turn = service.ask(incident_id, "What should I check first?")

    assert turn.grounded_answer
    assert turn.capability_answer
    store.close()


def test_chat_greeting_gets_a_plain_answer_with_no_incident_grounding(settings):
    """"hi" isn't a question about the incident -- it must get a plain
    answer with no Jira/RAG citations attached, not the incident's
    grounded/capability dual answer stretched to cover small talk."""
    store = IncidentStore(settings.db_path)
    incident_id = raise_and_store_b3_incident(settings, store)
    service = build_chat_service(settings, store)

    turn = service.ask(incident_id, "hi")

    assert turn.kind == "smalltalk"
    assert turn.citations == []
    assert turn.note is None
    assert turn.grounded_answer
    assert "fan" not in turn.grounded_answer.lower()
    store.close()


def test_chat_general_incident_question_notes_which_one_it_answered(settings):
    """A question about incidents in general ("what's going on") without
    naming one must say which incident it defaulted to, not silently
    answer as if the user had specified it."""
    store = IncidentStore(settings.db_path)
    incident_id = raise_and_store_b3_incident(settings, store)
    service = build_chat_service(settings, store)

    turn = service.ask(incident_id, "What's going on?")

    assert turn.kind == "text"
    assert turn.note is not None
    assert "B3" in turn.note
    assert turn.grounded_answer
    assert turn.capability_answer
    store.close()


def test_chat_turns_persist_and_list_in_order(settings):
    store = IncidentStore(settings.db_path)
    incident_id_a = raise_and_store_b3_incident(settings, store)

    other_incident = IncidentEvent(bench_id="B1", severity=Severity.WARNING)
    store.save_incident(other_incident)
    store.save_explanation(IncidentExplanation(incident_id=other_incident.incident_id, summary="unrelated"))

    service = build_chat_service(settings, store)
    first = service.ask(incident_id_a, "First question?")
    second = service.ask(incident_id_a, "Second question?")
    service.ask(other_incident.incident_id, "A question about a different incident")

    history = store.list_chat_turns(incident_id_a)

    assert [t.turn_id for t in history] == [first.turn_id, second.turn_id]
    assert [t.question for t in history] == ["First question?", "Second question?"]
    assert all(t.incident_id == incident_id_a for t in history)
    store.close()
