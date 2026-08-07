"""Local vision-language boundary: a multimodal model (default llava:13b)
running on Ollama on localhost. Images never leave the machine.

Unlike llm_client.py/jira_client.py/slack_client.py, this has no mock
fallback -- there's no meaningful canned answer for "describe this
image", so a failure just returns an honest, user-visible explanation
instead of a fabricated one.
"""

from __future__ import annotations

import logging

import httpx

from app.config import Settings

logger = logging.getLogger("labmate.vision")


class VisionClient:
    def __init__(self, settings: Settings) -> None:
        self._endpoint = settings.ollama_endpoint.rstrip("/")
        self._model = settings.ollama_vision_model
        self._client = httpx.Client(timeout=settings.vision_timeout_seconds)

    def analyze_image(self, message: str, image_base64: str) -> dict:
        try:
            response = self._client.post(
                f"{self._endpoint}/api/chat",
                json={
                    "model": self._model,
                    "messages": [{"role": "user", "content": message, "images": [image_base64]}],
                    "stream": False,
                },
            )
            response.raise_for_status()
            data = response.json()
            answer = (data.get("message") or {}).get("content", "").strip()
            if not answer:
                raise ValueError("empty response from vision model")
            logger.info("vision_analyze provider=%s status=ok", self._model)
            return {"answer": answer, "generated_by": self._model, "status": "ok"}
        except Exception as exc:
            logger.warning("vision_analyze provider=%s failed (%s)", self._model, exc)
            return {
                "answer": (
                    f"Image analysis is unavailable right now -- couldn't reach the local "
                    f"{self._model} model via Ollama at {self._endpoint}. Is `ollama serve` running "
                    f"and has `ollama pull {self._model}` completed?"
                ),
                "generated_by": "unavailable",
                "status": "error",
            }
