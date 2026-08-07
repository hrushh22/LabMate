"""VisionClient has no mock fallback -- unlike the other integrations,
there's no meaningful canned answer for "describe this image", so a
failure to reach Ollama must return an honest, user-visible explanation
instead of raising or fabricating a response."""

from __future__ import annotations

from app.integrations.vision_client import VisionClient


def test_analyze_image_returns_honest_message_when_ollama_unreachable(settings):
    unreachable = settings.model_copy(update={"ollama_endpoint": "http://127.0.0.1:1", "vision_timeout_seconds": 1.0})
    client = VisionClient(unreachable)

    result = client.analyze_image("What is in this image?", "not-real-base64")

    assert result["status"] == "error"
    assert result["generated_by"] == "unavailable"
    assert "unavailable" in result["answer"].lower()
    assert unreachable.ollama_vision_model in result["answer"]
