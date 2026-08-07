"""On-demand incident chat: the only place a real LLM call happens in this
app. Triggered exclusively by a human asking a question about a specific
incident -- never automatically. Reuses the same shared `VectorIndex` and
`LLMClient` instances Agent 2 uses, but Agent 2's own automatic investigation
is no longer part of the live pipeline (see `orchestrator.run_pipeline`'s
`_pending_root_cause`); this service is what actually answers questions.
"""

from __future__ import annotations

from typing import Optional

from app.config import Settings
from app.contracts import ChatTurn, IncidentEvent, IncidentExplanation, SimilarIncident
from app.integrations.llm_client import LLMClient
from app.rag.faiss_store import VectorIndex
from app.store.incident_store import IncidentStore


class ChatService:
    def __init__(self, settings: Settings, index: VectorIndex, llm_client: LLMClient, store: IncidentStore) -> None:
        self._settings = settings
        self._index = index
        self._llm_client = llm_client
        self._store = store

    def ask(self, incident_id: str, question: str) -> ChatTurn:
        incident = self._store.get_incident(incident_id)
        explanation = self._store.get_explanation(incident_id)
        root_cause = self._store.get_root_cause_report(incident_id)

        query = self._build_query(incident, explanation, question)
        hits = self._index.search(query, top_k=self._settings.rag_top_k)
        result, provider_name = self._llm_client.answer_chat(question, incident, explanation, root_cause, hits)

        # mode/note are new fields the LLM (or the mock's regex heuristic)
        # decides -- "specific"/absent behaves exactly as before this
        # feature existed. "smalltalk" means the question wasn't about an
        # incident at all, so the retrieved evidence -- searched for
        # regardless, since it's cheap and this is a single LLM call, not
        # two -- gets dropped rather than attached as misleading citations.
        mode = result.get("mode", "specific")
        citations = (
            []
            if mode == "smalltalk"
            else [
                SimilarIncident(
                    source=hit.record["source"],
                    ref_id=hit.record["id"],
                    title=hit.record["title"],
                    resolution=hit.record["resolution"],
                    similarity=round(hit.similarity, 3),
                )
                for hit in hits
            ]
        )

        turn = ChatTurn(
            incident_id=incident_id,
            question=question,
            grounded_answer=result["grounded_answer"],
            capability_answer=result["capability_answer"],
            citations=citations,
            generated_by=provider_name,
            kind="smalltalk" if mode == "smalltalk" else "text",
            note=result.get("note"),
        )
        self._store.save_chat_turn(turn)
        return turn

    @staticmethod
    def _build_query(incident: IncidentEvent, explanation: Optional[IncidentExplanation], question: str) -> str:
        """Mirrors `Agent2Investigator._build_query`, but tolerant of a
        missing explanation (chat must work even with no investigation
        history) and seeded with the user's actual question, since
        different questions about the same incident may reasonably want
        different retrieved evidence."""
        parts = [question]
        if explanation is not None:
            parts.append(explanation.summary)
            if explanation.physical_reason:
                parts.append(explanation.physical_reason)
            if explanation.digital_reason:
                parts.append(explanation.digital_reason)
        digital = incident.signals.get("digital")
        if digital:
            parts.append(f"event type {digital.get('event_type', '')}")
        return " ".join(parts)
