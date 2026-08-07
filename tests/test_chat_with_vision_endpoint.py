"""/chat_with_vision has two real paths (image -> VisionClient, file ->
existing Groq/mock chat pipeline via extracted text) and must 404/422
the same way the rest of the API does for a bad incident or a request
with neither attachment field set."""

from __future__ import annotations

import base64

from fastapi.testclient import TestClient

from tests.conftest import raise_bench_b3_incident


def test_vision_path_returns_honest_unavailable_message_without_ollama(client: TestClient):
    incident_id = raise_bench_b3_incident(client)

    response = client.post(
        "/chat_with_vision",
        json={"message": "What do you see?", "incident_id": incident_id, "image_base64": "not-real-base64"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["kind"] == "vision"
    assert body["incident_id"] == incident_id
    assert body["question"] == "What do you see?"
    assert body["generated_by"] == "unavailable"
    assert "unavailable" in body["grounded_answer"].lower()


def test_vision_turn_is_persisted_so_it_survives_a_poll_refresh(client: TestClient):
    """Regression: vision answers used to only exist in browser memory, so
    the dashboard's ~4s poll loop (which reloads chat history from the
    store) silently wiped them out shortly after they appeared."""
    incident_id = raise_bench_b3_incident(client)

    client.post(
        "/chat_with_vision",
        json={"message": "What do you see?", "incident_id": incident_id, "image_base64": "not-real-base64"},
    )

    history = client.get(f"/api/incidents/{incident_id}/chat").json()
    assert any(t["kind"] == "vision" and t["question"] == "What do you see?" for t in history)


def test_document_path_reuses_existing_chat_pipeline(client: TestClient):
    incident_id = raise_bench_b3_incident(client)
    file_text = base64.b64encode(b"Maintenance note: fan bearing replaced last week.").decode("ascii")

    response = client.post(
        "/chat_with_vision",
        json={
            "message": "Does this note explain the incident?",
            "incident_id": incident_id,
            "file_base64": file_text,
            "file_name": "note.txt",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["kind"] == "document"
    assert body["attachment_name"] == "note.txt"
    assert body["grounded_answer"]
    assert body["capability_answer"]

    # Reusing chat_service.ask() means it's persisted like any other turn,
    # and re-saved with kind="document" so a poll refresh still tags it
    # correctly instead of reverting to a plain text turn.
    history = client.get(f"/api/incidents/{incident_id}/chat").json()
    matching = [t for t in history if "Maintenance note" in t["question"]]
    assert matching
    assert matching[0]["kind"] == "document"
    assert matching[0]["attachment_name"] == "note.txt"


def test_requires_an_attachment(client: TestClient):
    incident_id = raise_bench_b3_incident(client)

    response = client.post(
        "/chat_with_vision",
        json={"message": "hello", "incident_id": incident_id},
    )

    assert response.status_code == 422


def test_404_for_unknown_incident(client: TestClient):
    response = client.post(
        "/chat_with_vision",
        json={"message": "hello", "incident_id": "INC-doesnotexist", "image_base64": "x"},
    )

    assert response.status_code == 404
