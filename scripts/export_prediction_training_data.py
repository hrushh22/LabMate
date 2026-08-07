"""Export captured real outcomes into a retraining JSON dataset."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.store.incident_store import IncidentStore


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=ROOT / "app" / "store" / "labmate.db")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--base",
        type=Path,
        help="Optional existing synthetic/real JSON dataset to merge before exporting.",
    )
    args = parser.parse_args()

    records: dict[str, dict[str, object]] = {}
    if args.base is not None:
        for record in json.loads(args.base.read_text(encoding="utf-8")):
            records[str(record["test_run_id"])] = record

    store = IncidentStore(str(args.db))
    try:
        for outcome in store.list_prediction_outcomes():
            payload = outcome.model_dump(mode="json")
            records[outcome.test_run_id] = payload
    finally:
        store.close()

    ordered = sorted(records.values(), key=lambda item: (str(item["completed_at"]), str(item["test_run_id"])))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(ordered, indent=2) + "\n", encoding="utf-8")
    real_count = sum(record.get("source") == "real" for record in ordered)
    print(f"Wrote {len(ordered)} records ({real_count} real) to {args.output}")


if __name__ == "__main__":
    main()
