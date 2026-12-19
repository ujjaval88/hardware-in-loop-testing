"""Coordinate qualification without depending on a transport or evidence format."""

from concurrent.futures import ThreadPoolExecutor

from configuration import INTERRUPTION_POINTS

from .backend_factory import select_slots
from .device_contract import ProductFailure

EXIT_CODES = {"passed": 0, "failed": 1, "invalid": 2}


def classify_failure(error, status):
    """Keep the original verdict and flag an unsafe slot separately."""
    result = {"status": status, "reason": str(error) or type(error).__name__}
    if getattr(error, "recovery_error", None):
        result["recovery_error"] = error.recovery_error
    return result


def run_qualification_case(operation, *args, **kwargs):
    """Classify one attempt without retrying a write or hiding a product defect."""
    try:
        state = operation(*args, **kwargs)
    except ProductFailure as error:
        return classify_failure(error, "failed")
    except AssertionError:
        # Broken runner invariants and test assertions must remain visible.
        raise
    except Exception as error:
        return classify_failure(error, "invalid")
    result = {"status": "passed"}
    if state is not None:
        result["state"] = state
    return result


def summarize_run_status(results, has_error=False):
    """Preserve observed product failures and reject empty or incomplete runs."""
    statuses = {result["status"] for result in results.values()}
    if "failed" in statuses:
        return "failed"
    if has_error or statuses != {"passed"}:
        return "invalid"
    return "passed"


def build_regression_steps():
    """Each update provisions its baseline. Restore the device once more at the end."""
    steps = [("control", None)]
    steps.extend(("interrupt", point) for point in INTERRUPTION_POINTS)
    steps.append(("provision", None))
    return steps


def run_ordered_steps(backend, steps, execute_step):
    """Run ordered cases or batches once, leaving unattempted steps marked skipped."""
    if backend not in ("physical", "simulator"):
        raise ValueError(f"Unknown backend: {backend}")

    # Shared hardware must stop on any non-pass.
    allowed_to_continue = {"passed"}
    if backend == "simulator":
        allowed_to_continue.add("failed")
    results = {step: {"status": "skipped"} for step in steps}
    for step in results:
        result = execute_step(step)
        results[step] = result
        if result.get("recovery_error") or result["status"] not in allowed_to_continue:
            break
    return results


def run_selected_devices(backend, bench, execute_slot, requested=None):
    """Validate all slots before dispatch and isolate shared physical equipment."""
    slots = select_slots(bench, requested)
    if backend == "simulator":
        with ThreadPoolExecutor(max_workers=len(slots)) as pool:
            jobs = {slot: pool.submit(execute_slot, slot) for slot in slots}
            return {slot: job.result() for slot, job in jobs.items()}
    return run_ordered_steps(backend, slots, execute_slot)


def simulator_arguments(options):
    """Translate the shared workflow request into the simulator subprocess arguments."""
    arguments = [options.workflow or "interrupt"]
    if options.slot is not None:
        arguments.extend(["--slots", str(options.slot)])
    if options.point:
        arguments.extend(["--points", options.point])
    return arguments
