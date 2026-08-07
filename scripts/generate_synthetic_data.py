"""Generates the synthetic RAG dataset LabMate ships with.

LabMate has no access to real Jira tickets, runbooks, or maintenance
history, so Agent 2's retrieval memory has to come from somewhere
realistic. This script builds that memory deterministically (seeded
RNG, no network calls) from a catalog of incident subtypes covering
every category in PLAN.md ("Synthetic Jira & incident knowledge base"):
hardware, environment, CI/CD, test infrastructure, software, and
RF-lab-specific.

Run it whenever the catalog below changes:

    .venv/Scripts/python.exe scripts/generate_synthetic_data.py

It (re)writes:
    app/rag/synthetic_jira_tickets.json
    app/rag/runbooks.json
    app/rag/maintenance_logs.json
    app/rag/seed_incidents.json
"""

from __future__ import annotations

import json
import random
from datetime import date, timedelta
from pathlib import Path
from typing import Any

RAG_DIR = Path(__file__).resolve().parent.parent / "app" / "rag"
BENCH_IDS = ["B1", "B2", "B3", "B4", "B5"]
PRIORITIES = ["Low", "Medium", "High", "Critical"]
STATUSES = ["Resolved", "Resolved", "Resolved", "Closed"]  # dataset is historical -> mostly resolved

# Each catalog entry fully describes one recurring incident subtype:
# how it presents, what physical/digital signals it produces, its root
# cause, how it was diagnosed and fixed, and how to prevent it. Tickets,
# runbooks, and seed incidents are all derived from these entries so the
# three datasets stay mutually consistent (a ticket's root_cause always
# matches its category's runbook).
CATALOG: list[dict[str, Any]] = [
    # --- Hardware ---
    dict(category="hardware", subtype="fan_degradation", event_type="timeout",
         title="pipeline timeout during validation run",
         symptoms=["Pipeline timed out after 300 seconds", "Temperature exceeded threshold"],
         temp_c=(39, 44), humidity_pct=(32, 40),
         root_cause="Cooling fan degradation reducing airflow across the DUT",
         investigation="Temperature rise consistently precedes timeout events by 30-90s.",
         resolution="Cooling fan replaced and airflow path cleaned.",
         preventive_action="Fan inspection every 30 days.",
         tags=["overheating", "timeout", "fan"]),
    dict(category="hardware", subtype="psu_instability", event_type="crash",
         title="test agent crash correlated with voltage rail sag",
         symptoms=["Test agent process crashed mid-run", "Bench power rail dipped below spec"],
         temp_c=(24, 29), humidity_pct=(35, 45),
         root_cause="Power supply unit instability under sustained load",
         investigation="Crash timestamps align with PSU rail voltage dips logged by the bench PDU.",
         resolution="PSU replaced with a higher-headroom unit.",
         preventive_action="Quarterly PSU load testing.",
         tags=["psu", "crash", "power"]),
    dict(category="hardware", subtype="dut_disconnect", event_type="error",
         title="DUT communication lost mid-test",
         symptoms=["Instrument reported DUT not responding", "Test aborted with comm error"],
         temp_c=(23, 27), humidity_pct=(34, 44),
         root_cause="Loose DUT interconnect due to thermal cycling",
         investigation="Connector inspection found partial seating after repeated thermal cycles.",
         resolution="Reseated connector and applied strain relief.",
         preventive_action="Strain-relief check during weekly bench audit.",
         tags=["dut", "connector", "comm-loss"]),
    dict(category="hardware", subtype="cable_issues", event_type="error",
         title="intermittent signal integrity errors",
         symptoms=["Sporadic CRC errors on data link", "Retries spiking above baseline"],
         temp_c=(23, 28), humidity_pct=(35, 46),
         root_cause="Degraded RF cable with intermittent shielding fault",
         investigation="Time-domain reflectometry located a shield fault near the connector boot.",
         resolution="Cable replaced with a certified low-loss assembly.",
         preventive_action="Annual cable TDR sweep.",
         tags=["cable", "signal-integrity", "intermittent"]),
    dict(category="hardware", subtype="sensor_failure", event_type="error",
         title="bench sensor reporting implausible readings",
         symptoms=["Temperature sensor stuck at a fixed value", "Readings inconsistent with adjacent benches"],
         temp_c=(0, 5), humidity_pct=(0, 10),
         root_cause="Failed temperature/humidity sensor module",
         investigation="Cross-checked against a handheld reference meter; sensor confirmed dead.",
         resolution="Sensor module replaced.",
         preventive_action="Sensor cross-validation during monthly calibration.",
         tags=["sensor", "hardware-failure"]),
    dict(category="hardware", subtype="board_overheating", event_type="timeout",
         title="board thermal shutdown during long-duration run",
         symptoms=["Board triggered thermal shutdown", "Pipeline timed out waiting for board response"],
         temp_c=(42, 48), humidity_pct=(30, 40),
         root_cause="Inadequate heatsink contact after a board swap",
         investigation="Thermal camera showed a hot spot at the heatsink mounting point.",
         resolution="Reapplied thermal paste and verified heatsink torque spec.",
         preventive_action="Heatsink torque check after every board swap.",
         tags=["overheating", "board", "thermal"]),
    dict(category="hardware", subtype="thermal_throttling", event_type="failure",
         title="performance regression traced to thermal throttling",
         symptoms=["Benchmark results below baseline", "Clock speed dropped mid-run"],
         temp_c=(40, 45), humidity_pct=(33, 42),
         root_cause="Thermal throttling from a clogged intake filter",
         investigation="Airflow measurement showed 60% reduction versus a clean-filter baseline.",
         resolution="Intake filter cleaned and airflow verified.",
         preventive_action="Filter cleaning added to the 30-day PM checklist.",
         tags=["throttling", "airflow", "performance"]),

    # --- Environment ---
    dict(category="environment", subtype="high_humidity", event_type="failure",
         title="condensation-related contact failure",
         symptoms=["Intermittent contact resistance faults", "Lab humidity above spec overnight"],
         temp_c=(22, 26), humidity_pct=(62, 75),
         root_cause="HVAC dehumidifier fault allowed condensation on exposed contacts",
         investigation="Facilities logs confirmed a dehumidifier outage overnight.",
         resolution="Contacts cleaned and dried; dehumidifier unit repaired.",
         preventive_action="Humidity alarm threshold lowered to 55%.",
         tags=["humidity", "condensation", "facilities"]),
    dict(category="environment", subtype="bench_humidity_warning", event_type="warning",
         title="bench humidity reading climbing toward warning threshold",
         symptoms=["Bench humidity sensor trending upward over several readings", "No hardware fault or condensation observed yet"],
         temp_c=(23, 27), humidity_pct=(61, 74),
         root_cause="Bench-local exhaust vent partially blocked, letting ambient moisture accumulate around the DUT",
         investigation="Reviewed the humidity trend line: a steady climb with no corresponding temperature spike, ruling out a sensor fault; vent inspection found debris restricting local exhaust airflow.",
         resolution="Vent cleared and local airflow verified back within spec; humidity trended back down within the hour.",
         preventive_action="Bench-local vents added to the 30-day PM checklist alongside intake filters.",
         tags=["humidity", "warning", "airflow", "environment"]),
    dict(category="environment", subtype="bench_humidity_critical", event_type="failure",
         title="bench humidity reading crossed the critical threshold",
         symptoms=["Bench humidity sensor reading above the critical threshold", "Reading sustained across multiple consecutive samples, not a single spike"],
         temp_c=(22, 26), humidity_pct=(76, 88),
         root_cause="Local ventilation fan at the bench failed, allowing humid ambient air to build up directly around the DUT independent of overall lab HVAC health",
         investigation="Lab-wide facilities telemetry showed nominal HVAC and dew point at the time, isolating the cause to this bench's own local ventilation rather than a room-wide environment issue.",
         resolution="Bench-local ventilation fan replaced; humidity returned below the warning threshold within 20 minutes of restart.",
         preventive_action="Bench-local ventilation fans added to quarterly hardware inspection, independent of the room-level HVAC check.",
         tags=["humidity", "critical", "ventilation", "environment"]),
    dict(category="environment", subtype="excessive_temperature", event_type="timeout",
         title="ambient temperature spike causing cascading timeouts",
         symptoms=["Multiple benches reporting elevated temperature", "Several pipelines timing out together"],
         temp_c=(40, 46), humidity_pct=(35, 45),
         root_cause="Lab HVAC failure raised ambient temperature lab-wide",
         investigation="Facility ticket confirmed an AHU compressor fault during the incident window.",
         resolution="HVAC serviced; benches given a cooldown period before rerun.",
         preventive_action="Lab-wide ambient temperature alert wired to facilities on-call.",
         tags=["hvac", "ambient", "overheating"]),
    dict(category="environment", subtype="unexpected_motion", event_type="error",
         title="unexpected bench disturbance during measurement",
         symptoms=["Motion sensor triggered mid-measurement", "Measurement flagged as unstable"],
         temp_c=(23, 27), humidity_pct=(35, 45),
         root_cause="Unauthorized bench access during a sensitive measurement window",
         investigation="Badge logs correlated the motion event with an after-hours access.",
         resolution="Measurement rerun after hours with restricted access.",
         preventive_action="Bench lockout indicator added during automated runs.",
         tags=["motion", "access-control", "measurement"]),
    dict(category="environment", subtype="humidity_warning_no_digital_failure", event_type="warning", count=6,
         title="humidity reading exceeds warning threshold, no digital failure",
         symptoms=["Bench humidity sensor reading exceeds the warning threshold",
                   "No digital failure observed yet on the affected bench"],
         temp_c=(22, 27), humidity_pct=(58, 74),
         root_cause="Local humidity buildup from a partially blocked bench exhaust vent, not yet severe enough to affect pipeline execution",
         investigation="Humidity trend reviewed against the warning threshold: the reading exceeded threshold with no corresponding pipeline or digital failure logged, consistent with early-stage environmental drift rather than a hardware or software fault.",
         resolution="Bench exhaust vent cleared; humidity returned below the warning threshold within the hour.",
         preventive_action="Bench-local humidity trend added to the daily automated health check.",
         tags=["humidity", "warning", "threshold", "no-digital-failure"]),
    dict(category="environment", subtype="humidity_warning_hvac_drift_no_digital_failure", event_type="warning", count=6,
         title="humidity reading exceeds warning threshold, no digital failure",
         symptoms=["Bench humidity sensor reading exceeds the warning threshold",
                   "No digital failure observed yet; lab-wide HVAC dew point trending upward"],
         temp_c=(22, 27), humidity_pct=(58, 74),
         root_cause="Lab HVAC dehumidification drifting out of spec, raising bench humidity gradually with no digital failure yet",
         investigation="Facilities HVAC telemetry showed a gradual dew-point rise correlated with the bench reading, with no corresponding digital failure, pointing at lab-wide HVAC drift rather than a bench-local fault.",
         resolution="HVAC dehumidification setpoint corrected; bench humidity returned below the warning threshold.",
         preventive_action="Lab-wide dew point added to the daily automated health check alongside bench-local humidity.",
         tags=["humidity", "warning", "threshold", "no-digital-failure", "hvac"]),
    dict(category="environment", subtype="humidity_warning_dehumidifier_degrading_no_digital_failure", event_type="warning", count=6,
         title="humidity reading exceeds warning threshold, no digital failure",
         symptoms=["Bench humidity sensor reading exceeds the warning threshold",
                   "No digital failure observed yet; dehumidifier runtime longer than baseline"],
         temp_c=(22, 27), humidity_pct=(58, 74),
         root_cause="Bench-local dehumidifier unit degrading, gradually losing capacity ahead of a full outage",
         investigation="Dehumidifier runtime logs showed longer cycles for the same humidity reduction versus baseline, with no digital failure logged, consistent with a unit nearing end of service life rather than a sudden failure.",
         resolution="Dehumidifier unit serviced; humidity returned below the warning threshold within the hour.",
         preventive_action="Dehumidifier runtime trend added to the monthly maintenance review.",
         tags=["humidity", "warning", "threshold", "no-digital-failure", "dehumidifier"]),
    dict(category="environment", subtype="humidity_warning_door_propped_no_digital_failure", event_type="warning", count=6,
         title="humidity reading exceeds warning threshold, no digital failure",
         symptoms=["Bench humidity sensor reading exceeds the warning threshold",
                   "No digital failure observed yet; a brief door-open window preceded the reading"],
         temp_c=(22, 27), humidity_pct=(58, 74),
         root_cause="Lab door propped open briefly, letting ambient humidity into the room before climate control recovered",
         investigation="Facilities badge log correlated a brief door-open window with the humidity rise; climate control recovered on its own shortly after, with no digital failure logged during the window.",
         resolution="Door closed; humidity returned below the warning threshold once climate control re-stabilized.",
         preventive_action="Door-open duration alert threshold lowered.",
         tags=["humidity", "warning", "threshold", "no-digital-failure", "facilities"]),
    dict(category="environment", subtype="humidity_critical_no_digital_failure", event_type="failure", count=6,
         title="humidity reading exceeds critical threshold with no digital failure",
         symptoms=["Bench humidity sensor reading exceeds the critical threshold on its own",
                   "No digital failure observed; the physical reading alone is in the critical range"],
         temp_c=(22, 27), humidity_pct=(75, 85),
         root_cause="Bench-local ventilation fan failure allowed humidity to climb into the critical range even though no pipeline or digital failure had occurred",
         investigation="Reading confirmed sustained above the critical humidity level across consecutive samples with no corresponding digital failure, distinguishing this from a correlated physical+digital incident and pointing at a local ventilation fault.",
         resolution="Bench-local ventilation fan replaced; humidity returned below the critical threshold within 20 minutes.",
         preventive_action="Bench-local ventilation fans added to the weekly critical-humidity watchlist.",
         tags=["humidity", "critical", "threshold", "no-digital-failure"]),
    dict(category="environment", subtype="humidity_critical_dehumidifier_outage_no_digital_failure", event_type="failure", count=6,
         title="humidity reading exceeds critical threshold with no digital failure",
         symptoms=["Bench humidity sensor reading exceeds the critical threshold on its own",
                   "No digital failure observed; dehumidifier unit found powered off"],
         temp_c=(22, 27), humidity_pct=(75, 85),
         root_cause="Bench-local dehumidifier unit outage allowed humidity to climb into the critical range with no digital failure",
         investigation="Dehumidifier unit found powered off during the incident window with no corresponding digital failure, isolating the cause to the outage rather than a correlated hardware/software fault.",
         resolution="Dehumidifier unit power restored and verified; humidity returned below the critical threshold.",
         preventive_action="Dehumidifier power state added to the bench health check.",
         tags=["humidity", "critical", "threshold", "no-digital-failure", "dehumidifier"]),
    dict(category="environment", subtype="humidity_critical_hvac_compressor_no_digital_failure", event_type="failure", count=6,
         title="humidity reading exceeds critical threshold with no digital failure",
         symptoms=["Bench humidity sensor reading exceeds the critical threshold on its own",
                   "No digital failure observed; facilities HVAC alarm logged a compressor fault around the same time"],
         temp_c=(22, 27), humidity_pct=(75, 85),
         root_cause="Lab HVAC compressor fault caused a sharp humidity rise into the critical range independent of any bench-local hardware or software fault",
         investigation="Facilities HVAC alarm log showed a compressor fault at the same time as the critical reading, with no corresponding digital failure, confirming a lab-wide environmental cause rather than a bench-local one.",
         resolution="HVAC compressor serviced by facilities; humidity returned below the critical threshold once cooling/dehumidification resumed.",
         preventive_action="HVAC compressor fault alarm wired directly into the bench health dashboard.",
         tags=["humidity", "critical", "threshold", "no-digital-failure", "hvac"]),
    dict(category="environment", subtype="humidity_critical_extended_door_open_no_digital_failure", event_type="failure", count=6,
         title="humidity reading exceeds critical threshold with no digital failure",
         symptoms=["Bench humidity sensor reading exceeds the critical threshold on its own",
                   "No digital failure observed; facilities badge log shows an extended door-open period"],
         temp_c=(22, 27), humidity_pct=(75, 85),
         root_cause="Lab door left open for an extended period let humidity climb into the critical range before climate control could recover, with no digital failure occurring",
         investigation="Facilities badge log showed the door held open well past the normal access window, with humidity climbing steadily throughout and no digital failure logged, pointing squarely at the extended exposure rather than a hardware fault.",
         resolution="Door closed and climate control allowed to recover; humidity returned below the critical threshold within 40 minutes.",
         preventive_action="Door-open duration alarm added specifically for extended (over 15 minute) openings.",
         tags=["humidity", "critical", "threshold", "no-digital-failure", "facilities"]),
    dict(category="environment", subtype="temperature_warning_fan_wear_no_digital_failure", event_type="warning", count=6,
         title="temperature reading exceeds warning threshold, no digital failure",
         symptoms=["Bench temperature sensor reading exceeds the warning threshold",
                   "No digital failure observed yet on the affected bench"],
         temp_c=(38.5, 42), humidity_pct=(35, 45),
         root_cause="Early-stage cooling fan bearing wear raising bench temperature gradually, not yet severe enough to affect pipeline execution",
         investigation="Temperature trend reviewed against the warning threshold: reading exceeded threshold with no corresponding pipeline or digital failure logged, consistent with early-stage fan wear rather than a full fan failure or software fault.",
         resolution="Fan bearing lubricated and RPM verified back within spec; temperature returned below the warning threshold within 30 minutes.",
         preventive_action="Fan RPM trend added to the daily automated health check.",
         tags=["temperature", "warning", "threshold", "no-digital-failure"]),
    dict(category="environment", subtype="temperature_warning_ambient_no_digital_failure", event_type="warning", count=6,
         title="temperature reading exceeds warning threshold, no digital failure",
         symptoms=["Bench temperature sensor reading exceeds the warning threshold",
                   "Other benches in the same lab zone also trending warm"],
         temp_c=(38.5, 42), humidity_pct=(35, 45),
         root_cause="Unusually warm ambient conditions in the lab raised bench temperature without any bench-local hardware fault",
         investigation="Cross-checked against neighboring bench temperature trends: a shared upward trend across the zone with no corresponding digital failure pointed at ambient conditions rather than a bench-local fault.",
         resolution="Lab HVAC setpoint adjusted; temperature returned below the warning threshold within the hour.",
         preventive_action="Zone-wide ambient temperature check added before flagging a bench-local fault.",
         tags=["temperature", "warning", "threshold", "no-digital-failure", "ambient"]),
    dict(category="environment", subtype="temperature_warning_airflow_no_digital_failure", event_type="warning", count=6,
         title="temperature reading exceeds warning threshold, no digital failure",
         symptoms=["Bench temperature sensor reading exceeds the warning threshold",
                   "No digital failure observed yet; intake airflow visibly reduced"],
         temp_c=(38.5, 42), humidity_pct=(35, 45),
         root_cause="Partially restricted intake airflow raising bench temperature before any pipeline was affected",
         investigation="Airflow measurement showed a moderate reduction versus baseline, not yet severe enough to have caused a digital failure, distinguishing this from a full thermal-throttling incident.",
         resolution="Intake path cleared of debris; airflow and temperature returned to baseline.",
         preventive_action="Intake airflow spot-check added to the weekly bench walkthrough.",
         tags=["temperature", "warning", "threshold", "no-digital-failure", "airflow"]),
    dict(category="environment", subtype="temperature_warning_sensor_drift_no_digital_failure", event_type="warning", count=6,
         title="temperature reading exceeds warning threshold, no digital failure",
         symptoms=["Bench temperature sensor reading exceeds the warning threshold",
                   "Reading inconsistent with a handheld reference measurement"],
         temp_c=(38.5, 42), humidity_pct=(35, 45),
         root_cause="Temperature sensor calibration drift causing an artificially high reading with no corresponding real thermal issue",
         investigation="Cross-checked the flagged reading against a handheld reference meter; the reference reading was within normal range, isolating the cause to sensor drift rather than an actual thermal event.",
         resolution="Sensor recalibrated against the reference meter; readings returned to expected accuracy.",
         preventive_action="Sensor cross-validation added to the monthly calibration routine.",
         tags=["temperature", "warning", "threshold", "no-digital-failure", "sensor-drift"]),
    dict(category="environment", subtype="lab_door_left_open", event_type="failure",
         title="airflow-sensitive test failed after door left open",
         symptoms=["Ambient temperature swing mid-run", "Calibration drift outside tolerance"],
         temp_c=(30, 36), humidity_pct=(45, 55),
         root_cause="Lab door propped open, disrupting climate-controlled airflow",
         investigation="Facilities badge log showed the door held open for 40 minutes.",
         resolution="Test rerun after re-establishing climate control; door closed.",
         preventive_action="Door-open alarm added to the lab access system.",
         tags=["airflow", "facilities", "calibration-drift"]),

    # --- CI/CD ---
    dict(category="ci_cd", subtype="pipeline_timeout", event_type="timeout",
         title="pipeline exceeded maximum runtime",
         symptoms=["Pipeline killed by CI timeout watchdog"],
         temp_c=(23, 27), humidity_pct=(35, 45),
         root_cause="Upstream dependency service degraded, slowing every stage",
         investigation="Stage timing breakdown showed the artifact-fetch stage 8x slower than baseline.",
         resolution="Pipeline rerun once the upstream service recovered.",
         preventive_action="Per-stage timeout added so slow stages fail fast instead of hanging.",
         tags=["timeout", "ci", "dependency"]),
    dict(category="ci_cd", subtype="agent_crash", event_type="crash",
         title="CI agent process crashed mid-job",
         symptoms=["Job marked failed with no logs after a fixed point"],
         temp_c=(23, 26), humidity_pct=(36, 44),
         root_cause="Out-of-memory kill on the CI agent host",
         investigation="Host syslog showed an OOM-killer event matching the crash timestamp.",
         resolution="Job resource limits reduced; agent host memory increased.",
         preventive_action="Memory usage alerting added to CI agent hosts.",
         tags=["crash", "ci", "oom"]),
    dict(category="ci_cd", subtype="build_failure", event_type="build_failure",
         title="build failed after dependency version bump",
         symptoms=["Compilation error in a transitive dependency"],
         temp_c=(23, 26), humidity_pct=(36, 44),
         root_cause="Unpinned transitive dependency introduced a breaking change",
         investigation="Diffing the lockfile against the last green build isolated the bumped package.",
         resolution="Dependency pinned to the last known-good version.",
         preventive_action="Lockfile drift check added as a pre-merge gate.",
         tags=["build", "dependency", "regression"]),
    dict(category="ci_cd", subtype="storage_exhaustion", event_type="failure",
         title="job failed writing artifacts: disk full",
         symptoms=["Artifact upload failed with ENOSPC"],
         temp_c=(23, 26), humidity_pct=(36, 44),
         root_cause="CI runner disk filled by unrotated build caches",
         investigation="Disk usage audit found 40GB of stale caches from abandoned branches.",
         resolution="Stale caches purged; runner disk freed.",
         preventive_action="Automatic cache eviction policy added (14-day TTL).",
         tags=["storage", "ci", "disk-full"]),
    dict(category="ci_cd", subtype="docker_failure", event_type="error",
         title="container failed to start in CI",
         symptoms=["Container exited immediately with code 125"],
         temp_c=(23, 26), humidity_pct=(36, 44),
         root_cause="Docker daemon on the runner hit a corrupted layer cache",
         investigation="Daemon logs showed a layer checksum mismatch on pull.",
         resolution="Runner's Docker layer cache cleared and daemon restarted.",
         preventive_action="Periodic layer-cache integrity check added to runner maintenance.",
         tags=["docker", "ci", "container"]),

    dict(category="ci_cd", subtype="pipeline_failure_no_physical_anomaly", event_type="failure", count=6,
         title="pipeline reported failure with no physical anomaly observed",
         symptoms=["Pipeline reported a failure event",
                   "No physical anomaly observed on the bench at the time of the failure"],
         temp_c=(23, 27), humidity_pct=(35, 45),
         root_cause="Test assertion failure caused by a flaky upstream test fixture, unrelated to bench environmental conditions",
         investigation="Physical sensor readings at the time of failure were entirely within normal range, ruling out an environmental cause; log inspection traced the failure to a non-deterministic fixture race condition.",
         resolution="Flaky fixture stabilized with a deterministic setup/teardown fix; pipeline rerun passed.",
         preventive_action="Flaky-test quarantine added to CI so a single non-deterministic fixture failure doesn't block the pipeline.",
         tags=["pipeline", "failure", "no-physical-anomaly"]),
    dict(category="ci_cd", subtype="pipeline_timeout_no_physical_anomaly", event_type="timeout", count=6,
         title="pipeline reported timeout with no physical anomaly observed",
         symptoms=["Pipeline reported a timeout event",
                   "No physical anomaly observed on the bench at the time of the timeout"],
         temp_c=(23, 27), humidity_pct=(35, 45),
         root_cause="Upstream dependency service degraded, slowing the pipeline past its timeout with no bench-local physical cause",
         investigation="Physical sensor readings at the time of the timeout were entirely within normal range, ruling out an environmental or thermal cause; stage timing showed the artifact-fetch stage abnormally slow, consistent with an upstream dependency issue.",
         resolution="Pipeline rerun once the upstream dependency service recovered.",
         preventive_action="Per-stage timeout added so a slow upstream dependency fails fast instead of hanging the whole pipeline.",
         tags=["pipeline", "timeout", "no-physical-anomaly"]),
    dict(category="ci_cd", subtype="pipeline_error_no_physical_anomaly", event_type="error", count=6,
         title="pipeline reported an error with no physical anomaly observed",
         symptoms=["Pipeline reported an error event",
                   "No physical anomaly observed on the bench at the time of the error"],
         temp_c=(23, 27), humidity_pct=(35, 45),
         root_cause="Unhandled exception in test harness code triggered by an edge-case input, unrelated to bench environmental conditions",
         investigation="Physical sensor readings at the time of the error were entirely within normal range; stack trace pointed to an unhandled exception in the harness's input-parsing path.",
         resolution="Input-parsing edge case fixed in the test harness; pipeline rerun passed.",
         preventive_action="Fuzz-style edge-case tests added for the harness's input parser.",
         tags=["pipeline", "error", "no-physical-anomaly"]),
    dict(category="ci_cd", subtype="pipeline_crash_no_physical_anomaly", event_type="crash", count=6,
         title="pipeline reported a crash with no physical anomaly observed",
         symptoms=["Pipeline reported a crash event",
                   "No physical anomaly observed on the bench at the time of the crash"],
         temp_c=(23, 27), humidity_pct=(35, 45),
         root_cause="Test agent process crashed due to an out-of-memory condition on the CI host, unrelated to bench environmental conditions",
         investigation="Physical sensor readings at the time of the crash were entirely within normal range; CI host syslog showed an OOM-killer event matching the crash timestamp.",
         resolution="Job resource limits reduced; CI agent host memory increased.",
         preventive_action="Memory usage alerting added to the CI agent host.",
         tags=["pipeline", "crash", "no-physical-anomaly"]),
    dict(category="ci_cd", subtype="pipeline_build_failure_no_physical_anomaly", event_type="build_failure", count=6,
         title="pipeline reported a build failure with no physical anomaly observed",
         symptoms=["Pipeline reported a build failure event",
                   "No physical anomaly observed on the bench at the time of the failure"],
         temp_c=(23, 27), humidity_pct=(35, 45),
         root_cause="Unpinned transitive dependency introduced a breaking change, unrelated to bench environmental conditions",
         investigation="Physical sensor readings at the time of the build failure were entirely within normal range; diffing the lockfile against the last green build isolated the bumped dependency.",
         resolution="Dependency pinned to the last known-good version; pipeline rerun passed.",
         preventive_action="Lockfile drift check added as a pre-merge gate.",
         tags=["pipeline", "build-failure", "no-physical-anomaly"]),

    # --- Test infrastructure ---
    dict(category="test_infra", subtype="instrument_comm_loss", event_type="error",
         title="lost communication with a lab instrument mid-sweep",
         symptoms=["GPIB/VISA timeout mid-measurement", "Sweep aborted"],
         temp_c=(23, 27), humidity_pct=(35, 45),
         root_cause="USB-GPIB adapter dropped enumeration under electrical noise",
         investigation="Adapter re-enumeration events found in the host's device log at the failure time.",
         resolution="Adapter moved to a shielded USB hub; sweep rerun successfully.",
         preventive_action="Shielded hub standardized across all instrument racks.",
         tags=["instrument", "comm-loss", "gpib"]),
    dict(category="test_infra", subtype="ads_job_failure", event_type="failure",
         title="automated data system job failed validation",
         symptoms=["ADS job completed but output failed schema validation"],
         temp_c=(23, 27), humidity_pct=(35, 45),
         root_cause="ADS template referenced a deprecated measurement macro",
         investigation="Job log showed the macro silently returning null instead of erroring.",
         resolution="Template updated to the current macro; historical data reprocessed.",
         preventive_action="Macro deprecation lint added to the ADS template review.",
         tags=["ads", "validation", "template"]),
    dict(category="test_infra", subtype="simulation_crash", event_type="crash",
         title="simulation engine crashed on a large sweep",
         symptoms=["Simulation process terminated unexpectedly"],
         temp_c=(23, 26), humidity_pct=(36, 44),
         root_cause="Simulation engine memory leak triggered on sweeps over 10k points",
         investigation="Memory profiling showed linear growth with sweep point count, never released.",
         resolution="Sweep chunked into smaller batches as a workaround pending a vendor patch.",
         preventive_action="Sweep size capped in the job template until the vendor fix ships.",
         tags=["simulation", "crash", "memory-leak"]),
    dict(category="test_infra", subtype="data_corruption", event_type="error",
         title="measurement dataset failed integrity check",
         symptoms=["Checksum mismatch on stored measurement data"],
         temp_c=(23, 27), humidity_pct=(35, 45),
         root_cause="Network storage write was interrupted by a switch failover",
         investigation="Storage array logs showed a failover event during the write window.",
         resolution="Corrupted dataset discarded; measurement rerun after failover resolved.",
         preventive_action="Write-then-verify checksum step added to the data pipeline.",
         tags=["data-corruption", "storage", "integrity"]),

    # --- Software ---
    dict(category="software", subtype="configuration_mismatch", event_type="failure",
         title="test failed due to stale bench configuration",
         symptoms=["Test expected config version N, bench reported N-1"],
         temp_c=(23, 27), humidity_pct=(35, 45),
         root_cause="Bench configuration sync job silently failed for one bench",
         investigation="Sync job logs showed a permissions error suppressed by a broad except clause.",
         resolution="Configuration manually resynced; sync job's error handling fixed.",
         preventive_action="Config sync now alerts on failure instead of swallowing errors.",
         tags=["configuration", "sync", "software-bug"]),
    dict(category="software", subtype="driver_incompatibility", event_type="error",
         title="instrument driver incompatible after OS patch",
         symptoms=["Driver failed to initialize after a Windows update"],
         temp_c=(23, 26), humidity_pct=(36, 44),
         root_cause="OS security patch broke a legacy driver's kernel interface",
         investigation="Driver vendor confirmed the incompatibility with the patch's KB number.",
         resolution="Driver updated to the vendor's patched build.",
         preventive_action="Patch staging environment added before lab-wide OS updates.",
         tags=["driver", "os-patch", "compatibility"]),
    dict(category="software", subtype="broken_dependency", event_type="build_failure",
         title="test harness broke after a shared library update",
         symptoms=["Import error at test harness startup"],
         temp_c=(23, 26), humidity_pct=(36, 44),
         root_cause="Shared library updated lab-wide without a compatibility check",
         investigation="Stack trace pointed to a removed symbol in the updated library.",
         resolution="Harness pinned to the previous library version until migrated.",
         preventive_action="Shared library updates now require a compatibility test pass first.",
         tags=["dependency", "software-bug", "regression"]),
    dict(category="software", subtype="invalid_firmware_deployment", event_type="error",
         title="DUT unresponsive after firmware deployment",
         symptoms=["DUT failed to enumerate after flashing"],
         temp_c=(23, 27), humidity_pct=(35, 45),
         root_cause="Firmware image built for the wrong hardware revision",
         investigation="Image metadata confirmed a hardware-revision mismatch.",
         resolution="Correct firmware image reflashed; DUT recovered.",
         preventive_action="Firmware deploy script now checks hardware revision before flashing.",
         tags=["firmware", "deployment", "dut"]),

    # --- RF-lab specific ---
    dict(category="rf_lab", subtype="pa_thermal_runaway", event_type="timeout",
         title="PA thermal runaway during characterization",
         symptoms=["PA case temperature climbing without stabilizing", "Sweep timed out"],
         temp_c=(55, 70), humidity_pct=(30, 40),
         root_cause="Power amplifier biased outside its safe operating area for the duty cycle used",
         investigation="Bias point compared against the datasheet SOA curve showed an out-of-spec setting.",
         resolution="Bias point corrected to the datasheet-recommended value; PA recovered.",
         preventive_action="SOA check added to the characterization job's pre-flight validation.",
         tags=["pa", "thermal-runaway", "rf"]),
    dict(category="rf_lab", subtype="vsa_vsg_comm_failure", event_type="error",
         title="VSA/VSG synchronization lost mid-measurement",
         symptoms=["Trigger sync error between VSA and VSG", "Measurement flagged invalid"],
         temp_c=(23, 27), humidity_pct=(35, 45),
         root_cause="LAN trigger cable degraded, causing intermittent sync loss",
         investigation="Swapping the trigger cable immediately resolved the sync error.",
         resolution="Trigger cable replaced.",
         preventive_action="Trigger cable added to the annual cable replacement schedule.",
         tags=["vsa", "vsg", "sync", "rf"]),
    dict(category="rf_lab", subtype="calibration_drift", event_type="failure",
         title="measurement out of tolerance: calibration drift",
         symptoms=["S-parameter measurement outside expected tolerance band"],
         temp_c=(23, 27), humidity_pct=(35, 45),
         root_cause="VNA calibration drifted past its recommended recalibration interval",
         investigation="Cal-check standard measurement showed drift exceeding the tolerance band.",
         resolution="VNA recalibrated with a fresh cal kit.",
         preventive_action="Cal-check standard measurement automated before every measurement session.",
         tags=["calibration", "vna", "rf", "drift"]),
    dict(category="rf_lab", subtype="load_pull_setup_failure", event_type="error",
         title="load-pull tuner failed to reach target impedance",
         symptoms=["Tuner position error", "Load-pull sweep aborted"],
         temp_c=(24, 29), humidity_pct=(33, 42),
         root_cause="Mechanical tuner motor slipped, losing position calibration",
         investigation="Tuner self-test after the failure confirmed a position calibration fault.",
         resolution="Tuner re-homed and position-calibrated.",
         preventive_action="Tuner self-test added before every load-pull session.",
         tags=["load-pull", "tuner", "rf"]),
    dict(category="rf_lab", subtype="dpd_training_job_crash", event_type="crash",
         title="DPD training job crashed before convergence",
         symptoms=["DPD training process terminated with no output model"],
         temp_c=(24, 30), humidity_pct=(33, 42),
         root_cause="DPD training input capture included a transient outside the linear region",
         investigation="Capture buffer inspection found a transient spike from a nearby PA startup.",
         resolution="Capture window re-triggered after the transient cleared; training completed.",
         preventive_action="Transient guard added to the DPD capture trigger logic.",
         tags=["dpd", "training", "rf"]),
    dict(category="rf_lab", subtype="measurement_sync_failure", event_type="failure",
         title="multi-instrument measurement desynchronized",
         symptoms=["Timestamp misalignment between instruments in a combined measurement"],
         temp_c=(23, 27), humidity_pct=(35, 45),
         root_cause="Reference clock distribution amplifier had a marginal output on one port",
         investigation="Phase noise measurement isolated the marginal port on the distribution amp.",
         resolution="Distribution amplifier replaced.",
         preventive_action="Reference clock health check added to the monthly PM checklist.",
         tags=["sync", "reference-clock", "rf"]),
]

MAINTENANCE_TYPES = [
    ("fan_inspection", "Inspected and cleaned bench cooling fans; verified RPM within spec."),
    ("calibration", "Performed routine sensor calibration against a certified reference."),
    ("cable_replacement", "Replaced aging RF cables identified during the annual sweep."),
    ("filter_cleaning", "Cleaned intake air filters and verified airflow."),
    ("firmware_update", "Applied the latest stable firmware to bench control electronics."),
    ("psu_load_test", "Ran a PSU load test across the full operating range; no anomalies."),
    ("connector_torque_check", "Verified connector torque specs on all DUT interfaces."),
    ("reference_clock_check", "Verified reference clock distribution phase noise within spec."),
]

TECHNICIANS = ["A. Rao", "M. Chen", "J. Okafor", "S. Patel", "L. Martins", "T. Nguyen"]


def _rand_date(rng: random.Random, start: date, end: date) -> date:
    delta_days = (end - start).days
    return start + timedelta(days=rng.randint(0, delta_days))


def build_tickets(rng: random.Random, per_subtype: int = 3) -> list[dict[str, Any]]:
    tickets: list[dict[str, Any]] = []
    counter = 1
    start, end = date(2025, 1, 1), date(2026, 7, 1)
    for entry in CATALOG:
        # Most subtypes use the flat `per_subtype` default; a handful of
        # single-signal (no-paired-signal) subtypes set an explicit "count"
        # to get denser RAG coverage without inflating every other category.
        subtype_count = entry.get("count", per_subtype)
        for _ in range(subtype_count):
            bench_id = rng.choice(BENCH_IDS)
            created = _rand_date(rng, start, end)
            temp_c = round(rng.uniform(*entry["temp_c"]), 1)
            humidity_pct = round(rng.uniform(*entry["humidity_pct"]), 1)
            pipeline_id = str(rng.randint(1000, 9999))
            ticket = {
                "ticket_id": f"LAB-{counter:03d}",
                "title": f"Bench {bench_id} {entry['title']}",
                "created_date": created.isoformat(),
                "bench_id": bench_id,
                "priority": rng.choice(PRIORITIES),
                "status": rng.choice(STATUSES),
                "symptoms": entry["symptoms"],
                "physical_signals": {
                    "temperature_c": temp_c,
                    "humidity_pct": humidity_pct,
                    "motion": False,
                },
                "digital_signals": {
                    "pipeline_id": pipeline_id,
                    "event_type": entry["event_type"],
                    "raw_log_line": f"ERROR: pipeline #{pipeline_id} reported {entry['event_type']}",
                },
                "root_cause": entry["root_cause"],
                "investigation_notes": entry["investigation"],
                "resolution": entry["resolution"],
                "preventive_action": entry["preventive_action"],
                "time_to_resolution_hours": rng.choice([1, 2, 4, 6, 8, 12, 24]),
                "tags": entry["tags"] + [entry["category"]],
            }
            tickets.append(ticket)
            counter += 1
    return tickets


def build_runbooks(rng: random.Random) -> list[dict[str, Any]]:
    runbooks = []
    for i, entry in enumerate(CATALOG, start=1):
        runbooks.append(
            {
                "runbook_id": f"RB-{i:03d}",
                "title": f"Diagnosing {entry['subtype'].replace('_', ' ')}",
                "category": entry["category"],
                "applies_to_tags": entry["tags"],
                "symptoms": entry["symptoms"],
                "diagnostic_steps": [
                    "Confirm the anomaly is reproducible: re-check the latest sensor reading and log tail for the affected bench.",
                    f"Look for: {entry['investigation'].lower()}",
                    f"Likely root cause if confirmed: {entry['root_cause']}",
                ],
                "recovery_playbook": [
                    "Pause the affected pipeline.",
                    entry["resolution"],
                    "Verify with a rerun before closing the incident.",
                ],
                "preventive_action": entry["preventive_action"],
            }
        )
    return runbooks


def build_maintenance_logs(rng: random.Random, count: int = 24) -> list[dict[str, Any]]:
    logs = []
    start, end = date(2025, 6, 1), date(2026, 7, 1)
    for i in range(1, count + 1):
        maint_type, note = rng.choice(MAINTENANCE_TYPES)
        logs.append(
            {
                "log_id": f"MAINT-{i:03d}",
                "bench_id": rng.choice(BENCH_IDS),
                "date": _rand_date(rng, start, end).isoformat(),
                "maintenance_type": maint_type,
                "performed_by": rng.choice(TECHNICIANS),
                "notes": note,
            }
        )
    return logs


def build_seed_incidents(tickets: list[dict[str, Any]], runbooks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normalized, flat records for FAISS indexing -- one per ticket plus
    one per runbook, sharing a common searchable-text shape so Agent 2
    can retrieve across both without special-casing the source type."""
    seeds: list[dict[str, Any]] = []
    for t in tickets:
        text = " ".join(
            [
                t["title"],
                " ".join(t["symptoms"]),
                t["root_cause"],
                t["investigation_notes"],
                t["resolution"],
                " ".join(t["tags"]),
            ]
        )
        seeds.append(
            {
                "id": t["ticket_id"],
                "source": "ticket",
                "bench_id": t["bench_id"],
                "title": t["title"],
                "text": text,
                "root_cause": t["root_cause"],
                "resolution": t["resolution"],
                "tags": t["tags"],
            }
        )
    for r in runbooks:
        text = " ".join(
            [r["title"], " ".join(r["symptoms"]), " ".join(r["diagnostic_steps"]), " ".join(r["recovery_playbook"])]
        )
        seeds.append(
            {
                "id": r["runbook_id"],
                "source": "runbook",
                "bench_id": None,
                "title": r["title"],
                "text": text,
                "root_cause": r["diagnostic_steps"][-1].replace("Likely root cause if confirmed: ", ""),
                "resolution": r["recovery_playbook"][1],
                "tags": r["applies_to_tags"],
            }
        )
    return seeds


def main() -> None:
    rng = random.Random(42)
    tickets = build_tickets(rng)
    runbooks = build_runbooks(rng)
    maintenance_logs = build_maintenance_logs(rng)
    seed_incidents = build_seed_incidents(tickets, runbooks)

    RAG_DIR.mkdir(parents=True, exist_ok=True)
    (RAG_DIR / "synthetic_jira_tickets.json").write_text(json.dumps(tickets, indent=2), encoding="utf-8")
    (RAG_DIR / "runbooks.json").write_text(json.dumps(runbooks, indent=2), encoding="utf-8")
    (RAG_DIR / "maintenance_logs.json").write_text(json.dumps(maintenance_logs, indent=2), encoding="utf-8")
    (RAG_DIR / "seed_incidents.json").write_text(json.dumps(seed_incidents, indent=2), encoding="utf-8")

    print(f"Wrote {len(tickets)} tickets, {len(runbooks)} runbooks, "
          f"{len(maintenance_logs)} maintenance logs, {len(seed_incidents)} seed incidents to {RAG_DIR}")


if __name__ == "__main__":
    main()
