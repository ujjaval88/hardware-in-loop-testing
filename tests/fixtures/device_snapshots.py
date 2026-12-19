"""Normalized snapshots shared by workflow and adapter contract tests."""

from configuration import BASELINE_FW, BASELINE_MODEL, CANDIDATE_FW, CANDIDATE_MODEL


def make_boot_snapshot(active_bank="A", fallback_state="valid"):
    """Build a simulated diagnostic response for the requested boot bank."""
    version, model = (
        (BASELINE_FW, BASELINE_MODEL)
        if active_bank == "A"
        else (CANDIDATE_FW, CANDIDATE_MODEL)
    )
    return dict(
        info=dict(
            boot_slot=active_bank,
            fw_version=version,
            model_version=model,
            calibration_id="fixture",
        ),
        diag=dict(
            boot_env=dict(active=active_bank, bootcount=0, upgrade_available=0),
            model=dict(loaded_version=model, sha256=model),
            slots={
                "A": dict(version=BASELINE_FW, state=fallback_state),
                "B": dict(
                    version=CANDIDATE_FW,
                    state="incomplete" if active_bank == "A" else "valid",
                ),
            },
        ),
    )


def make_baseline_snapshot():
    """Represent a verified provisioned device with two valid baseline banks."""
    snapshot = make_boot_snapshot()
    snapshot["diag"]["slots"]["B"] = dict(version=BASELINE_FW, state="valid")
    return snapshot
