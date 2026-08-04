"""Runs the deterministic Bench B3 overheating story end-to-end through
the real agent pipeline and writes the result to `web/demo_data/*.json`
-- the static snapshots the dashboard's "demo mode" loads directly, with
no backend required (works from GitHub Pages).

    .venv/Scripts/python.exe scripts/run_demo_scenario.py
"""

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import Settings
from app.orchestrator import Orchestrator
from app.services.demo_service import DemoService

DEMO_DATA_DIR = ROOT / "web" / "demo_data"

_FILE_MAP = {
    "device_status": "device_status.json",
    "bench_health": "bench_health.json",
    "sensor_readings": "sensor_readings.json",
    "log_events": "log_events.json",
    "incidents": "incidents.json",
    "root_cause_reports": "root_cause_reports.json",
    "response_plans": "response_plans.json",
    "recovery": "recovery.json",
}


def main() -> None:
    # Isolated, throwaway DB/index -- this script's job is to produce
    # static JSON, not to mutate the app's real runtime state.
    with tempfile.TemporaryDirectory() as tmp:
        settings = Settings(
            db_path=str(Path(tmp) / "demo_scenario.db"),
            faiss_index_path=str(Path(tmp) / "demo_scenario_index.npz"),
            llm_backend="mock",
        )
        orchestrator = Orchestrator(settings)
        result = DemoService(orchestrator).run_bench_b3_overheating()
        orchestrator.store.close()  # release the sqlite handle before the tempdir is removed (Windows)

    DEMO_DATA_DIR.mkdir(parents=True, exist_ok=True)
    timeline = {"story": "Bench B3 overheating causes pipeline timeout", "steps": result["log"]}
    (DEMO_DATA_DIR / "demo_timeline.json").write_text(json.dumps(timeline, indent=2), encoding="utf-8")

    for key, filename in _FILE_MAP.items():
        (DEMO_DATA_DIR / filename).write_text(json.dumps(result[key], indent=2), encoding="utf-8")

    print("Demo scenario steps:")
    for step in result["log"]:
        print(f"  - {step}")
    print(f"\nWrote {len(_FILE_MAP) + 1} demo_data files to {DEMO_DATA_DIR}")


if __name__ == "__main__":
    main()
