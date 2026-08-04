"""Agent 2 -- Investigate with RAG + LLM.

Turns an `IncidentEvent`/`IncidentExplanation` pair into a retrieval
query, searches the synthetic incident corpus, and asks the LLM client
for a grounded `RootCauseReport`. Never hallucinates: the prompt (see
`llm_client.py`) instructs the model to ground its answer in the
retrieved evidence, and the mock fallback derives its answer directly
from that evidence with no synthesis at all.
"""

from __future__ import annotations

from app.config import Settings
from app.contracts import IncidentEvent, IncidentExplanation, RootCauseReport, SimilarIncident
from app.integrations.llm_client import LLMClient
from app.rag.faiss_store import VectorIndex


class Agent2Investigator:
    def __init__(self, settings: Settings, index: VectorIndex, llm_client: LLMClient) -> None:
        self._settings = settings
        self._index = index
        self._llm_client = llm_client

    def investigate(self, incident: IncidentEvent, explanation: IncidentExplanation) -> RootCauseReport:
        query = self._build_query(incident, explanation)
        hits = self._index.search(query, top_k=self._settings.rag_top_k)
        result, provider_name = self._llm_client.generate_root_cause(incident, explanation, hits)

        similar_incidents = [
            SimilarIncident(
                source=hit.record["source"],
                ref_id=hit.record["id"],
                title=hit.record["title"],
                resolution=hit.record["resolution"],
                similarity=round(hit.similarity, 3),
            )
            for hit in hits
        ]
        return RootCauseReport(
            incident_id=incident.incident_id,
            root_cause=result["root_cause"],
            confidence=result["confidence"],
            similar_incidents=similar_incidents,
            recommended_fix=result["recommended_fix"],
            generated_by=provider_name,
        )

    @staticmethod
    def _build_query(incident: IncidentEvent, explanation: IncidentExplanation) -> str:
        parts = [explanation.summary]
        if explanation.physical_reason:
            parts.append(explanation.physical_reason)
        if explanation.digital_reason:
            parts.append(explanation.digital_reason)
        digital = incident.signals.get("digital")
        if digital:
            parts.append(f"event type {digital.get('event_type', '')}")
        return " ".join(parts)
