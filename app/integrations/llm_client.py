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
from typing import Optional, Protocol

import httpx

from app.config import Settings
from app.contracts import IncidentEvent, IncidentExplanation, RootCauseReport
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

_CHAT_SYSTEM_PROMPT = (
    "You are LabMate's incident chat assistant for an engineering lab. A human may "
    "ask you about a specific incident (given below, with its signals/severity, any "
    "prior investigation, and retrieved evidence from historical tickets and "
    "runbooks), about lab incidents in general without naming one, or something with "
    "nothing to do with any of that (a greeting, thanks, or unrelated small talk). "
    "First silently decide which of these three the question is:\n"
    '- "specific": clearly about the incident described below -- what happened, why, '
    "how to fix it, its signals, and so on.\n"
    '- "general": about incidents/lab issues in general but doesn\'t say which one -- '
    '"what\'s going on", "what\'s the latest issue", "any problems today".\n'
    '- "smalltalk": nothing to do with this incident or lab troubleshooting at all -- '
    "greetings, thanks, unrelated questions, casual conversation.\n\n"
    "Respond with STRICT JSON only, no prose, no markdown fences, matching exactly "
    'this shape: {"mode": "specific"|"general"|"smalltalk", "note": string or null, '
    '"grounded_answer": string, "capability_answer": string}.\n\n'
    'If mode="specific": note=null. `grounded_answer` must stick ONLY to the '
    "retrieved evidence -- if it's thin or absent, say so honestly rather than "
    "inventing a match. `capability_answer` should combine that evidence with your "
    "own general engineering/troubleshooting knowledge for a fuller, more actionable "
    "suggestion. These two fields must give genuinely different answers -- do not "
    "just repeat grounded_answer into capability_answer.\n"
    'If mode="general": set `note` to one short sentence telling the user they '
    "didn't name a specific incident, so you're answering about the most recent one "
    "(mention its bench and severity). Then fill grounded_answer/capability_answer "
    "exactly as you would for \"specific\", answering about the incident below.\n"
    'If mode="smalltalk": note=null, capability_answer="". Put a normal, friendly, '
    "helpful reply in grounded_answer using your own general knowledge only -- do "
    "NOT mention the incident, retrieved evidence, or lab context at all, even "
    "though it's included below for the other two modes."
)


class LLMProvider(Protocol):
    name: str

    def generate_root_cause(
        self, incident: IncidentEvent, explanation: IncidentExplanation, evidence: list[SearchHit]
    ) -> dict:
        """Returns {"root_cause": str, "confidence": float, "recommended_fix": str}."""
        ...

    def answer_chat(
        self,
        question: str,
        incident: IncidentEvent,
        explanation: Optional[IncidentExplanation],
        root_cause: Optional[RootCauseReport],
        evidence: list[SearchHit],
    ) -> dict:
        """Returns {"mode": "specific"|"general"|"smalltalk", "note": str | None,
        "grounded_answer": str, "capability_answer": str}."""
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
        content = self._chat(self._settings.inference_cloud_model, _SYSTEM_PROMPT, user_prompt)
        return _extract_json(content)

    def answer_chat(
        self,
        question: str,
        incident: IncidentEvent,
        explanation: Optional[IncidentExplanation],
        root_cause: Optional[RootCauseReport],
        evidence: list[SearchHit],
    ) -> dict:
        investigated = root_cause is not None and root_cause.generated_by != "pending"
        prior = (
            f'Prior investigation: root_cause="{root_cause.root_cause}" '
            f'recommended_fix="{root_cause.recommended_fix}"'
            if investigated
            else "No investigation has run yet for this incident."
        )
        user_prompt = (
            f"Question about incident on bench {incident.bench_id}, severity={incident.severity.value}: "
            f"{question}\n\n"
            f"Summary: {explanation.summary if explanation else '(no explanation recorded)'}\n"
            f"Signals: {json.dumps(incident.signals)}\n"
            f"{prior}\n\n"
            f"Retrieved evidence:\n{_format_evidence(evidence)}\n\n"
            "Respond with the JSON object described in your instructions."
        )
        content = self._chat(
            self._settings.inference_cloud_model, _CHAT_SYSTEM_PROMPT, user_prompt, max_tokens=900
        )
        return _extract_json(content)

    def _chat(self, model: str, system_prompt: str, user_prompt: str, max_tokens: int = 500) -> str:
        response = self._client.post(
            "/chat/completions",
            json={
                "model": model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": 0.2,
                "max_tokens": max_tokens,
            },
        )
        response.raise_for_status()
        body = response.json()
        return body["choices"][0]["message"]["content"]


class GroqProvider:
    """Live, OpenAI-compatible Chat Completions API -- same shape as
    Cirrascale, but Groq's LPU inference is fast enough that the existing
    30s client timeout is rarely relevant (typical calls are well under a
    second), and Groq's `response_format: json_object` gives real
    JSON-mode enforcement instead of relying on prompt instructions alone."""

    name = "groq"

    def __init__(self, settings: Settings) -> None:
        if not settings.groq_api_key:
            raise RuntimeError("GROQ_API_KEY is not set; cannot use LLM_BACKEND=groq")
        self._settings = settings
        self._client = httpx.Client(
            base_url=settings.groq_endpoint,
            headers={"Authorization": f"Bearer {settings.groq_api_key}"},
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
        content = self._chat(self._settings.groq_model, _SYSTEM_PROMPT, user_prompt)
        return _extract_json(content)

    def answer_chat(
        self,
        question: str,
        incident: IncidentEvent,
        explanation: Optional[IncidentExplanation],
        root_cause: Optional[RootCauseReport],
        evidence: list[SearchHit],
    ) -> dict:
        investigated = root_cause is not None and root_cause.generated_by != "pending"
        prior = (
            f'Prior investigation: root_cause="{root_cause.root_cause}" '
            f'recommended_fix="{root_cause.recommended_fix}"'
            if investigated
            else "No investigation has run yet for this incident."
        )
        user_prompt = (
            f"Question about incident on bench {incident.bench_id}, severity={incident.severity.value}: "
            f"{question}\n\n"
            f"Summary: {explanation.summary if explanation else '(no explanation recorded)'}\n"
            f"Signals: {json.dumps(incident.signals)}\n"
            f"{prior}\n\n"
            f"Retrieved evidence:\n{_format_evidence(evidence)}\n\n"
            "Respond with the JSON object described in your instructions."
        )
        content = self._chat(self._settings.groq_model, _CHAT_SYSTEM_PROMPT, user_prompt, max_tokens=900)
        return _extract_json(content)

    def _chat(self, model: str, system_prompt: str, user_prompt: str, max_tokens: int = 500) -> str:
        response = self._client.post(
            "/chat/completions",
            json={
                "model": model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": 0.2,
                "max_tokens": max_tokens,
                "response_format": {"type": "json_object"},
            },
        )
        response.raise_for_status()
        body = response.json()
        return body["choices"][0]["message"]["content"]


_SMALLTALK_RE = re.compile(
    r"^\s*(hi|hello|hey|yo|sup|howdy|good\s?morning|good\s?afternoon|good\s?evening|"
    r"how\s?are\s?you|what'?s\s?up|thanks?( you)?|thx|bye|goodbye|see\s?ya|"
    r"who\s?are\s?you|what\s?are\s?you|what'?s\s?your\s?name)\s*[!?.]*\s*$",
    re.IGNORECASE,
)
_GENERAL_RE = re.compile(
    r"\b(what'?s\s?(going\s?on|the\s?(latest|status)|happening)|"
    r"any\s?(issues?|problems?|incidents?)|latest\s?(issue|incident|problem)|"
    r"what\s?happened)\b",
    re.IGNORECASE,
)


class MockLLMProvider:
    """Deterministic fallback: synthesizes an answer straight from the
    top retrieved evidence hit, no network, no randomness. Always
    succeeds -- this is what keeps a demo alive with no credentials,
    no network, and no live provider.

    Mode classification here is necessarily a plain regex heuristic (no
    real model to ask) -- narrow and allowlist-based on purpose, so any
    question that doesn't clearly match "greeting/thanks/farewell" or
    "asking about incidents in general" falls through to "specific",
    the existing default behavior, rather than risking a false-positive
    smalltalk match on a real troubleshooting question."""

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

    def answer_chat(
        self,
        question: str,
        incident: IncidentEvent,
        explanation: Optional[IncidentExplanation],
        root_cause: Optional[RootCauseReport],
        evidence: list[SearchHit],
    ) -> dict:
        if _SMALLTALK_RE.match(question):
            return {
                "mode": "smalltalk",
                "note": None,
                "grounded_answer": "Hi! I'm LabMate's incident assistant -- ask me about a specific "
                "bench incident and I'll pull up what's known about it.",
                "capability_answer": "",
            }

        note = None
        if _GENERAL_RE.search(question):
            note = (
                f"You didn't name a specific incident, so here's the most recent one: "
                f"bench {incident.bench_id}, severity {incident.severity.value}."
            )

        investigated = root_cause is not None and root_cause.generated_by != "pending"
        if not evidence:
            grounded = (
                f"No new similar incidents were retrieved for this question; prior investigation "
                f"found: {root_cause.root_cause}"
                if investigated
                else f"No similar historical incidents were found for bench {incident.bench_id}."
            )
            capability = (
                "No historical match to build on -- as a general troubleshooting step, check for "
                "recent environmental or configuration changes around this bench and escalate to a "
                "human engineer if the anomaly persists."
            )
            return {
                "mode": "general" if note else "specific",
                "note": note,
                "grounded_answer": grounded,
                "capability_answer": capability,
            }
        top = evidence[0]
        grounded = (
            f'Based on {top.record["source"]} {top.record["id"]} ("{top.record["title"]}"): '
            f'root cause was "{top.record["root_cause"]}", resolved by {top.record["resolution"]}.'
        )
        capability = (
            f"{top.record['resolution']} In general, for this class of issue it's also worth checking "
            f"whether the same root cause (\"{top.record['root_cause']}\") is recurring across other "
            f"benches, and scheduling preventive maintenance if so."
        )
        return {
            "mode": "general" if note else "specific",
            "note": note,
            "grounded_answer": grounded,
            "capability_answer": capability,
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

    def answer_chat(
        self,
        question: str,
        incident: IncidentEvent,
        explanation: Optional[IncidentExplanation],
        root_cause: Optional[RootCauseReport],
        evidence: list[SearchHit],
    ) -> dict:
        raise NotImplementedError(
            "LLM_BACKEND=npu is not implemented yet -- it requires the QUAD MCP server "
            "and a converted on-device model bundle. Use LLM_BACKEND=cirrascale or mock."
        )


def get_llm_provider(settings: Settings) -> LLMProvider:
    if settings.llm_backend == "cirrascale":
        return CirrascaleProvider(settings)
    if settings.llm_backend == "groq":
        return GroqProvider(settings)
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

    @property
    def active_provider_name(self) -> str:
        """What actually got constructed ("cirrascale"/"mock"/"npu") --
        not what `LLM_BACKEND` was configured to. Used by the dashboard's
        device-status card so it reflects reality (e.g. a missing API key
        silently falling back to mock), not just the config flag."""
        return self._primary.name

    def generate_root_cause(
        self, incident: IncidentEvent, explanation: IncidentExplanation, evidence: list[SearchHit]
    ) -> tuple[dict, str]:
        return self._call_with_fallback("generate_root_cause", _validate, incident, explanation, evidence)

    def answer_chat(
        self,
        question: str,
        incident: IncidentEvent,
        explanation: Optional[IncidentExplanation],
        root_cause: Optional[RootCauseReport],
        evidence: list[SearchHit],
    ) -> tuple[dict, str]:
        return self._call_with_fallback(
            "answer_chat", _validate_chat, question, incident, explanation, root_cause, evidence
        )

    def _call_with_fallback(self, method_name: str, validator, *args) -> tuple[dict, str]:
        start = time.perf_counter()
        try:
            result = getattr(self._primary, method_name)(*args)
            validator(result)
            latency_ms = (time.perf_counter() - start) * 1000
            logger.info(
                "llm_call method=%s provider=%s model=%s latency_ms=%.0f success=true",
                method_name,
                self._primary.name,
                self._settings.inference_cloud_model if self._primary.name == "cirrascale" else "-",
                latency_ms,
            )
            return result, self._primary.name
        except Exception as exc:
            latency_ms = (time.perf_counter() - start) * 1000
            logger.warning(
                "llm_call method=%s provider=%s latency_ms=%.0f success=false error=%s -- falling back to mock",
                method_name,
                self._primary.name,
                latency_ms,
                exc,
            )
            result = getattr(self._fallback, method_name)(*args)
            return result, self._fallback.name


def _validate(result: dict) -> None:
    required = {"root_cause", "confidence", "recommended_fix"}
    missing = required - result.keys()
    if missing:
        raise ValueError(f"LLM response missing required keys: {missing}")
    if not isinstance(result["confidence"], (int, float)) or not (0 <= result["confidence"] <= 1):
        raise ValueError(f"LLM response confidence out of range: {result['confidence']!r}")


def _validate_chat(result: dict) -> None:
    required = {"grounded_answer", "capability_answer"}
    missing = required - result.keys()
    if missing:
        raise ValueError(f"LLM chat response missing required keys: {missing}")
    mode = result.get("mode", "specific")
    if mode not in {"specific", "general", "smalltalk"}:
        raise ValueError(f"LLM chat response has invalid mode: {mode!r}")
