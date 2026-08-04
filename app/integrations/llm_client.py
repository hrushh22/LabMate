"""LLM boundary for Agent 2's grounded root-cause reasoning.

Three providers behind one interface:
  - CirrascaleProvider   -- live, OpenAI-compatible Chat Completions API
  - MockLLMProvider      -- deterministic, derived from retrieved evidence,
                             zero network calls; the safety net so a demo
                             never fails on a missing key or a flaky network
  - FutureNPUProvider    -- stub for the eventual Snapdragon on-device swap

`LLMClient` is what the rest of the app imports: it always tries the
configured primary provider first and transparently falls back to the
mock on any failure, so callers never need their own try/except.
"""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Protocol

import httpx

from app.config import Settings
from app.contracts import IncidentEvent, IncidentExplanation
from app.rag.faiss_store import SearchHit

logger = logging.getLogger("labmate.llm")

_JSON_BLOCK_RE = re.compile(r"\{.*\}", re.DOTALL)

_SYSTEM_PROMPT = (
    "You are LabMate's root-cause investigation agent for an engineering lab. "
    "You are given a correlated physical+digital incident plus retrieved evidence "
    "from historical tickets and runbooks. Respond with STRICT JSON only, no prose, "
    "no markdown fences, matching exactly this shape: "
    '{"root_cause": string, "confidence": number between 0 and 1, "recommended_fix": string}. '
    "Ground your answer in the provided evidence. If the evidence is weak or absent, "
    "say so honestly in root_cause and lower confidence accordingly -- never invent an "
    "incident that wasn't in the evidence."
)


class LLMProvider(Protocol):
    name: str

    def generate_root_cause(
        self, incident: IncidentEvent, explanation: IncidentExplanation, evidence: list[SearchHit]
    ) -> dict:
        """Returns {"root_cause": str, "confidence": float, "recommended_fix": str}."""
        ...


def _format_evidence(evidence: list[SearchHit]) -> str:
    if not evidence:
        return "(no similar historical incidents were retrieved)"
    lines = []
    for hit in evidence:
        r = hit.record
        lines.append(
            f"- [{r['source']}:{r['id']}] similarity={hit.similarity:.2f} title=\"{r['title']}\" "
            f"root_cause=\"{r['root_cause']}\" resolution=\"{r['resolution']}\""
        )
    return "\n".join(lines)


def _extract_json(text: str) -> dict:
    match = _JSON_BLOCK_RE.search(text)
    if not match:
        raise ValueError(f"no JSON object found in LLM response: {text[:200]!r}")
    return json.loads(match.group(0))


class CirrascaleProvider:
    name = "cirrascale"

    def __init__(self, settings: Settings) -> None:
        if not settings.inference_cloud_api_key:
            raise RuntimeError("INFERENCE_CLOUD_API_KEY is not set; cannot use LLM_BACKEND=cirrascale")
        self._settings = settings
        self._client = httpx.Client(
            base_url=settings.inference_cloud_endpoint,
            headers={"Authorization": f"Bearer {settings.inference_cloud_api_key}"},
            timeout=settings.llm_timeout_seconds,
        )

    def generate_root_cause(
        self, incident: IncidentEvent, explanation: IncidentExplanation, evidence: list[SearchHit]
    ) -> dict:
        user_prompt = (
            f"Incident on bench {incident.bench_id}, severity={incident.severity.value}.\n"
            f"Summary: {explanation.summary}\n"
            f"Signals: {json.dumps(incident.signals)}\n\n"
            f"Retrieved evidence:\n{_format_evidence(evidence)}\n\n"
            "Respond with the JSON object described in your instructions."
        )
        content = self._chat(self._settings.inference_cloud_model, user_prompt)
        return _extract_json(content)

    def _chat(self, model: str, user_prompt: str) -> str:
        response = self._client.post(
            "/chat/completions",
            json={
                "model": model,
                "messages": [
                    {"role": "system", "content": _SYSTEM_PROMPT},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": 0.2,
                "max_tokens": 500,
            },
        )
        response.raise_for_status()
        body = response.json()
        return body["choices"][0]["message"]["content"]


class MockLLMProvider:
    """Deterministic fallback: synthesizes an answer straight from the
    top retrieved evidence hit, no network, no randomness. Always
    succeeds -- this is what keeps a demo alive with no credentials,
    no network, and no live provider."""

    name = "mock"

    def generate_root_cause(
        self, incident: IncidentEvent, explanation: IncidentExplanation, evidence: list[SearchHit]
    ) -> dict:
        if not evidence:
            return {
                "root_cause": "Unable to determine root cause -- no similar historical incidents found",
                "confidence": 0.3,
                "recommended_fix": "Escalate to a human engineer for manual investigation.",
            }
        top = evidence[0]
        return {
            "root_cause": top.record["root_cause"],
            "confidence": round(min(0.95, max(0.4, top.similarity)), 2),
            "recommended_fix": f"{top.record['resolution']} (based on {top.record['source']} {top.record['id']})",
        }


class FutureNPUProvider:
    """Stub for the on-device Snapdragon NPU LLM swap (Genie/QNN).

    Not implemented: this requires the QUAD MCP server to be registered
    in the session (`QUAD_MCP_TOKEN`) and a model bundle built via the
    `quad-npu-prereqs` -> `quad-convert` skills. See PLAN.md's
    "Deferred to a later phase" note.
    """

    name = "npu"

    def generate_root_cause(
        self, incident: IncidentEvent, explanation: IncidentExplanation, evidence: list[SearchHit]
    ) -> dict:
        raise NotImplementedError(
            "LLM_BACKEND=npu is not implemented yet -- it requires the QUAD MCP server "
            "and a converted on-device model bundle. Use LLM_BACKEND=cirrascale or mock."
        )


def get_llm_provider(settings: Settings) -> LLMProvider:
    if settings.llm_backend == "cirrascale":
        return CirrascaleProvider(settings)
    if settings.llm_backend == "npu":
        return FutureNPUProvider()
    return MockLLMProvider()


class LLMClient:
    """What Agent 2 actually calls. Tries the configured primary
    provider; falls back to the deterministic mock on any failure so a
    live-provider outage never breaks the pipeline."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        try:
            self._primary: LLMProvider = get_llm_provider(settings)
        except Exception as exc:  # missing key, bad config, etc.
            logger.warning("primary LLM provider unavailable (%s); using mock for this session", exc)
            self._primary = MockLLMProvider()
        self._fallback = MockLLMProvider()

    def generate_root_cause(
        self, incident: IncidentEvent, explanation: IncidentExplanation, evidence: list[SearchHit]
    ) -> tuple[dict, str]:
        start = time.perf_counter()
        try:
            result = self._primary.generate_root_cause(incident, explanation, evidence)
            _validate(result)
            latency_ms = (time.perf_counter() - start) * 1000
            logger.info(
                "llm_call provider=%s model=%s latency_ms=%.0f success=true",
                self._primary.name,
                self._settings.inference_cloud_model if self._primary.name == "cirrascale" else "-",
                latency_ms,
            )
            return result, self._primary.name
        except Exception as exc:
            latency_ms = (time.perf_counter() - start) * 1000
            logger.warning(
                "llm_call provider=%s latency_ms=%.0f success=false error=%s -- falling back to mock",
                self._primary.name,
                latency_ms,
                exc,
            )
            result = self._fallback.generate_root_cause(incident, explanation, evidence)
            return result, self._fallback.name


def _validate(result: dict) -> None:
    required = {"root_cause", "confidence", "recommended_fix"}
    missing = required - result.keys()
    if missing:
        raise ValueError(f"LLM response missing required keys: {missing}")
    if not isinstance(result["confidence"], (int, float)) or not (0 <= result["confidence"] <= 1):
        raise ValueError(f"LLM response confidence out of range: {result['confidence']!r}")
