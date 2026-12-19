"""Test logic depends only on device operations and normalized snapshots."""

from configuration import (
    BASELINE_FW,
    CANDIDATE_FW,
    INTERRUPTION_POINTS,
    MODEL_BY_FIRMWARE,
)

from .device_contract import (
    DeviceBackend,
    DeviceReadyTimeout,
    InvalidTest,
    ProductFailure,
    RecoveryBackend,
    UpdateBackend,
)


def verify_device_state(
    snapshot,
    version,
    *,
    check_both_banks=False,
    expected_bank=None,
    reference=None,
    product_check=False,
):
    """Check firmware, model, bank integrity and calibration against expectations."""
    info, diagnostics = snapshot["info"], snapshot["diag"]
    active_bank = info["boot_slot"]
    model = MODEL_BY_FIRMWARE[version]
    boot_environment = diagnostics["boot_env"]
    checks = {
        "firmware": info["fw_version"] == version,
        "model": info["model_version"]
        == diagnostics["model"]["loaded_version"]
        == model,
        "active bank": active_bank in ("A", "B")
        and boot_environment["active"] == active_bank,
        "target": expected_bank is None or active_bank == expected_bank,
        "banks": all(
            diagnostics["slots"][bank_id]["state"] == "valid"
            and diagnostics["slots"][bank_id]["version"] == version
            for bank_id in (("A", "B") if check_both_banks else (active_bank,))
        ),
    }
    if check_both_banks:
        checks["boot environment"] = (
            boot_environment["bootcount"] == boot_environment["upgrade_available"] == 0
        )
    if reference:
        checks["calibration"] = (
            reference["info"]["calibration_id"] == info["calibration_id"]
        )
        if reference["info"]["model_version"] == model:
            checks["model digest"] = (
                reference["diag"]["model"]["sha256"] == diagnostics["model"]["sha256"]
            )
    mismatches = [name for name, ok in checks.items() if not ok]
    if mismatches:
        raise (ProductFailure if product_check else InvalidTest)(
            "Mismatch: " + ", ".join(mismatches)
        )


def provision_baseline(device: RecoveryBackend, image, initial_state=None):
    """Restore both banks and verify the baseline survives another power cycle."""
    device.restore_via_usb(image)
    restored = device.wait_until_ready()
    verify_device_state(
        restored, image.version, check_both_banks=True, reference=initial_state
    )
    device.cycle_power()
    after_power_cycle = device.wait_until_ready()
    verify_device_state(
        after_power_cycle, image.version, check_both_banks=True, reference=restored
    )
    return after_power_cycle


def inactive_bank(baseline):
    """Select the opposite bank only when the baseline identifies a valid bank."""
    original = baseline["info"]["boot_slot"]
    if original not in ("A", "B"):
        raise InvalidTest("Unknown baseline boot bank")
    return "B" if original == "A" else "A"


def verify_product_boot(
    snapshot, baseline, version, bank, *, reference=None, final=False
):
    """Check each product boot against the original bank and the previous boot."""
    verify_device_state(
        snapshot,
        version,
        expected_bank=bank,
        reference=reference or baseline,
        product_check=True,
    )
    original = baseline["info"]["boot_slot"]
    if snapshot["diag"]["slots"][original] != baseline["diag"]["slots"][original]:
        raise ProductFailure("Original firmware bank changed")
    if final:
        environment = snapshot["diag"]["boot_env"]
        if environment["bootcount"] != 0 or environment["upgrade_available"] != 0:
            raise ProductFailure("Pending boot flags after qualification")


def verify_cold_boot(device, baseline, first_boot, *, final=False):
    """Require the same bank, firmware and model after an independent power cycle."""
    device.cycle_power()
    snapshot = device.wait_until_ready()
    info = first_boot["info"]
    verify_product_boot(
        snapshot,
        baseline,
        info["fw_version"],
        info["boot_slot"],
        reference=first_boot,
        final=final,
    )
    return snapshot


def run_update_control(device: UpdateBackend, baseline, candidate):
    """Verify the upgrade survives a cold boot before permitting rollback."""
    target_bank = inactive_bank(baseline)
    if device.start_firmware_update(candidate) != target_bank:
        raise ProductFailure("Update did not target inactive bank")
    updated = device.wait_for_reboot()
    verify_product_boot(updated, baseline, candidate.version, target_bank)
    verify_cold_boot(device, baseline, updated)
    device.request_rollback()
    restored = device.wait_for_reboot()
    original = baseline["info"]
    verify_product_boot(
        restored, baseline, original["fw_version"], original["boot_slot"], final=True
    )
    return restored


def run_power_cut_test(device: DeviceBackend, baseline, candidate, cut_point, log):
    """Require safe bank selection and a persistent boot after a confirmed cut."""
    target_bank = inactive_bank(baseline)
    cut = device.interrupt_firmware_update(candidate, cut_point, target_bank)
    state = device.wait_until_ready()
    active_bank = state["info"]["boot_slot"]
    version = candidate.version if active_bank == target_bank else BASELINE_FW
    verify_product_boot(state, baseline, version, active_bank)
    if active_bank == target_bank and cut["state"] == "writing":
        raise ProductFailure("Booted interrupted write")
    log("first boot", state)
    return verify_cold_boot(device, baseline, state, final=True)


def run_prepared_update(device, baseline, candidate, *, point=None, log=None):
    """Start from a verified baseline without automatically retrying failed writes."""
    verify_device_state(baseline, BASELINE_FW, check_both_banks=True)
    if point is None:
        return run_update_control(device, baseline, candidate)
    if point not in INTERRUPTION_POINTS or not callable(log):
        raise InvalidTest("Unknown interruption point or missing evidence logger")
    return run_power_cut_test(device, baseline, candidate, point, log)


def check_ready_device(device, read_state):
    """Gate normal-mode state reads on successful bench health checks."""
    device.check_bench_health()
    return read_state()


def _read_initial_state(device, log):
    """Allow USB provisioning when the existing firmware cannot boot."""
    try:
        return device.wait_until_ready()
    except DeviceReadyTimeout:
        log("initial boot timeout", "attempting USB provisioning")
        return None


def _recover_after_failure(device, image, baseline, log):
    """Attempt recovery without masking the original qualification failure."""
    try:
        provision_baseline(device, image, baseline)
        log("recovery", "successful")
    except Exception as error:
        log("recovery error", repr(error))
        return repr(error)
    return None


def run_workflow(device: DeviceBackend, mode, images, log):
    """Orchestrate simulator cases with automatic USB cleanup after failure."""

    if mode == "health":
        return check_ready_device(device, device.wait_until_ready)
    if mode not in ("provision", "control") and mode not in INTERRUPTION_POINTS:
        raise InvalidTest("Unknown qualification workflow")
    initial_state = check_ready_device(device, lambda: _read_initial_state(device, log))
    baseline = provision_baseline(device, images[BASELINE_FW], initial_state)
    if mode == "provision":
        return baseline
    try:
        point = None if mode == "control" else mode
        return run_prepared_update(
            device, baseline, images[CANDIDATE_FW], point=point, log=log
        )
    except (DeviceReadyTimeout, ProductFailure) as original:
        log("before recovery", repr(original))
        original.recovery_error = _recover_after_failure(
            device, images[BASELINE_FW], baseline, log
        )
        raise
