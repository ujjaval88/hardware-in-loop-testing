"""Shared qualification settings for the simulator and offline analysis."""

import json
from decimal import Decimal
import math
import os
import re
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent
SPIN_AXIS_METRIC = "spin_axis_deg"


CONFIGURATION_FILE = PROJECT_DIR / "config" / "qualification.json"


def validate_slot_selection(inventory):
    """Return enabled slots in configured order after checking both lists."""
    if not isinstance(inventory, dict):
        raise ValueError("Expected a bench configuration object")
    enabled = inventory.get("enabled_device_slots")
    quarantined = inventory.get("quarantined_device_slots")
    for slots in (enabled, quarantined):
        if (
            not isinstance(slots, list)
            or any(type(slot) is not int or slot < 1 for slot in slots)
            or len(set(slots)) != len(slots)
        ):
            raise ValueError("Expected unique positive integer slot numbers")
    if not enabled or set(enabled).intersection(quarantined):
        raise ValueError("Enable at least one slot and keep quarantined slots separate")
    return enabled


def validate_release_versions(baseline, candidate):
    """Ensure the two releases have distinct numeric firmware and model versions."""
    for field in ("firmware_version", "model_version"):
        if baseline[field] == candidate[field]:
            raise ValueError(f"Expected two distinct values for {field}")
        for version in (baseline[field], candidate[field]):
            if not isinstance(version, str) or not re.fullmatch(
                r"[0-9]+(?:\.[0-9]+)+", version
            ):
                raise ValueError(f"Invalid {field}: {version}")


def validate_analysis_settings(analysis):
    """Require spin axis in the comparison and enough samples to compute an interval."""
    metrics = analysis["measurement_metrics"]
    if SPIN_AXIS_METRIC not in metrics or len(set(metrics)) != len(metrics):
        raise ValueError("Expected unique metrics including spin axis")
    sample_count = analysis["bootstrap_sample_count"]
    if type(sample_count) is not int or sample_count < 1:
        raise ValueError("Expected a positive bootstrap sample count")


def validate_power_cut_points(cut_points):
    """Check that each power cut has a safe directory name and a valid trigger."""
    if not isinstance(cut_points, dict) or not cut_points:
        raise ValueError("No interruption points")
    # Workflow names are reserved by the harness command line.
    for case_name, cut_trigger in cut_points.items():
        if not isinstance(cut_trigger, dict):
            raise ValueError(f"Invalid interruption point {case_name}")
        update_phase = cut_trigger.get("update_phase")
        progress_percent = cut_trigger.get("progress_percent")
        if not re.fullmatch("[a-z][a-z0-9_-]*", case_name) or case_name in (
            "health",
            "provision",
            "control",
            "interrupt",
        ):
            raise ValueError(f"Invalid case name {case_name}")
        if (
            update_phase not in ("writing", "verifying", "rebooting")
            or type(progress_percent) is not int
            or (update_phase == "writing" and not 0 < progress_percent < 100)
            or (update_phase != "writing" and progress_percent != 100)
        ):
            raise ValueError(f"Invalid interruption point {case_name}")


def power_cut_milliseconds(timers):
    """Convert the shared outage target exactly for millisecond-based controllers."""
    seconds = timers.get("power_cut_duration")
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("Expected a positive power_cut_duration in seconds")
    milliseconds = Decimal(str(seconds)) * 1000
    if milliseconds != int(milliseconds):
        raise ValueError("Power cut must last a whole number of milliseconds")
    return int(milliseconds)


def validate_qualification_settings(settings):
    """Check both parts of the qualification before starting any tests."""
    if settings.get("device_backend") not in ("simulator", "physical"):
        raise ValueError("device_backend must be simulator or physical")
    for key in ("simulator_bench_configuration", "physical_bench_configuration"):
        if not isinstance(settings.get(key), str) or not settings[key].strip():
            raise ValueError(f"Expected a file path for {key}")
    if "simulator_bench" in settings:
        raise ValueError("Move inline simulator settings to the simulator bench file")
    validate_release_versions(
        settings["baseline_release"], settings["candidate_release"]
    )
    validate_analysis_settings(settings["golden_dataset_analysis"])
    validate_timing(settings["timing_seconds"])
    power_cut_milliseconds(settings["timing_seconds"])
    validate_power_cut_points(settings.get("firmware_power_cut_points"))


def validate_timing(timers):
    """Reject nonpositive or nonfinite timeouts before starting a workflow."""
    for timer_name, duration in timers.items():
        if (
            type(duration) not in (int, float)
            or not math.isfinite(duration)
            or duration <= 0
        ):
            raise ValueError(f"Invalid duration for {timer_name}")


def bench_configuration_path(settings, backend):
    """Resolve configured paths from the project root, preserving absolute paths."""
    return PROJECT_DIR / Path(settings[f"{backend}_bench_configuration"]).expanduser()


def load_qualification_settings(path):
    """Read and validate the shared JSON file once for all project modules."""
    settings = json.loads(path.read_text(encoding="utf-8-sig"))
    validate_qualification_settings(settings)
    return settings


def default_kit_directory(settings):
    """Prefer the shell override over the project-relative kit location."""
    environment_path = os.getenv("RC7_KIT")
    if environment_path:
        return Path(environment_path).expanduser().resolve()
    return PROJECT_DIR / settings["kit_directory"]


# Both the harness and the analysis import these shared settings.
SETTINGS = load_qualification_settings(CONFIGURATION_FILE)
KIT_DIR = default_kit_directory(SETTINGS)
RUNS_DIR = PROJECT_DIR / SETTINGS["results_directory"]
SECONDS = SETTINGS["timing_seconds"]
POWER_CUT_MS = power_cut_milliseconds(SECONDS)
INTERRUPTION_POINTS = {
    name: (point["update_phase"], point["progress_percent"])
    for name, point in SETTINGS["firmware_power_cut_points"].items()
}

ANALYSIS = SETTINGS["golden_dataset_analysis"]
BASELINE_FW = SETTINGS["baseline_release"]["firmware_version"]
CANDIDATE_FW = SETTINGS["candidate_release"]["firmware_version"]
BASELINE_MODEL = SETTINGS["baseline_release"]["model_version"]
CANDIDATE_MODEL = SETTINGS["candidate_release"]["model_version"]
MODEL_BY_FIRMWARE = {BASELINE_FW: BASELINE_MODEL, CANDIDATE_FW: CANDIDATE_MODEL}
