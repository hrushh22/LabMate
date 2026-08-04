"""Learning Feedback Loop.

After a recovery closes, ask whether the recommendation was actually
correct. If so (and the caller opts in), append the real resolution to
the synthetic incident corpus and rebuild the live vector index in
place -- so the very next investigation on this process can retrieve
the newly learned incident, not just after a restart. This is what
"LabMate gets smarter over time" (PLAN.md) means concretely.
"""

from __future__ import annotations

import json
from pathlib import Path

from app.config import Settings
from app.contracts import LearningFeedback
from app.rag.faiss_store import VectorIndex, _hash_file
from app.store.incident_store import IncidentStore


class LearningService:
    def __init__(self, settings: Settings, store: IncidentStore, index: VectorIndex) -> None:
        self._settings = settings
        self._store = store
        self._index = index
        self._seed_path = Path(settings.seed_incidents_path)

    def submit_feedback(
        self,
        incident_id: str,
        recommendation_correct: bool,
        final_resolution: str,
        should_store_in_rag: bool = True,
    ) -> LearningFeedback:
        feedback = LearningFeedback(
            incident_id=incident_id,
            recommendation_correct=recommendation_correct,
            final_resolution=final_resolution,
            should_store_in_rag=should_store_in_rag,
        )
        self._store.save_feedback(feedback)

        if should_store_in_rag and recommendation_correct:
            # Bug #1 fix: only write to RAG when the recommendation was
            # confirmed correct. Writing a disproven root cause would
            # institutionalise a known-wrong answer as grounding evidence.
            self._append_and_rebuild(incident_id, feedback)

        return feedback

    def _append_and_rebuild(self, incident_id: str, feedback: LearningFeedback) -> None:
        incident = self._store.get_incident(incident_id)
        report = self._store.get_root_cause_report(incident_id)
        if incident is None or report is None:
            return  # nothing meaningful to learn from

        records: list[dict] = json.loads(self._seed_path.read_text(encoding="utf-8"))
        records.append(
            {
                "id": f"LEARNED-{incident_id}",
                "source": "learned_incident",
                "bench_id": incident.bench_id,
                "title": f"Bench {incident.bench_id} resolved incident: {report.root_cause}",
                "text": " ".join([report.root_cause, feedback.final_resolution, incident.severity.value]),
                "root_cause": report.root_cause,
                "resolution": feedback.final_resolution,
                "tags": ["learned", incident.bench_id],
            }
        )
        self._seed_path.write_text(json.dumps(records, indent=2), encoding="utf-8")

        # Rebuild the shared in-memory index immediately (and re-persist
        # it) so this process's next Agent 2 call benefits right away.
        new_hash = _hash_file(self._seed_path)
        self._index.build(records, source_hash=new_hash)
        self._index.save(self._settings.faiss_index_path)
