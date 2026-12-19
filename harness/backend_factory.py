"""Select authorized slots and construct their adapters without contacting equipment."""

from configuration import SETTINGS, validate_slot_selection

from .device_contract import require_valid_setup


def select_slots(bench, requested=None):
    """Preserve requested order and reject the entire selection if any slot is unsafe."""
    enabled = validate_slot_selection(bench)
    if requested is None:
        return tuple(enabled)
    if not isinstance(requested, (tuple, list)) or not requested:
        raise ValueError("Select at least one slot")
    if any(type(slot) is not int or slot not in enabled for slot in requested):
        raise ValueError("Slot unavailable or quarantined")
    if len(set(requested)) != len(requested):
        raise ValueError("Duplicate slot selection")
    return tuple(requested)


def create_device(
    slot,
    workflow,
    *,
    backend=None,
    wiring=None,
    log=None,
    inventory=None,
    controller=None,
):
    """Bind a selected slot to the adapter required by the requested operation."""
    if backend is None:
        backend = SETTINGS["device_backend"]
    if backend == "simulator":
        from configuration import INTERRUPTION_POINTS

        from .simulator_adapter import SimulatorDeviceAdapter
        from .simulator_config import BENCH

        if (
            workflow not in ("health", "provision", "control", "interrupt")
            and workflow not in INTERRUPTION_POINTS
        ):
            raise ValueError(f"Unknown simulator workflow: {workflow}")
        if inventory is not None or controller is not None:
            raise ValueError("Physical settings require the physical backend")

        select_slots(BENCH, [slot])
        require_valid_setup(
            isinstance(wiring, dict)
            and type(wiring.get("slot")) is int
            and wiring["slot"] == slot
            and callable(log),
            "Expected matching simulator wiring and event logger",
        )
        return SimulatorDeviceAdapter(wiring, log)
    if backend != "physical":
        raise ValueError(f"Unknown backend: {backend}")

    if wiring is not None or log is not None:
        raise ValueError("Simulator wiring requires the simulator backend")

    from .physical_adapter import PhysicalDeviceAdapter

    if workflow not in ("health", "provision", "control", "interrupt"):
        raise ValueError("Unsupported physical workflow")
    return PhysicalDeviceAdapter(slot, inventory, controller)
