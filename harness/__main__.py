import argparse
import json
import time
from datetime import datetime, timezone
from pathlib import Path

from configuration import (
    BASELINE_FW,
    CANDIDATE_FW,
    INTERRUPTION_POINTS,
    KIT_DIR,
    RUNS_DIR,
    SECONDS,
)

from .backend_factory import create_device, select_slots
from .device_contract import FirmwareImage, InvalidTest, require_valid_setup
from .event_logging import create_event_logger
from .firmware_workflows import run_workflow
from .qualification_report import collect_simulator_case_records, write_report
from .runner import (
    EXIT_CODES,
    build_regression_steps,
    run_ordered_steps,
    run_qualification_case,
    run_selected_devices,
    summarize_run_status,
)
from .simulator_adapter import download_bench_journal, send_request
from .simulator_config import BENCH


def run_single_case(directory, wiring, mode, images):
    """Execute one case and record its result alongside the raw serial log."""
    directory.mkdir()
    log = create_event_logger(directory / "events.jsonl")

    def execute():
        """Capture the serial stream around exactly one simulator workflow."""
        device = create_device(
            wiring["slot"], mode, backend="simulator", wiring=wiring, log=log
        )
        with device.capture_serial_log(directory / "serial.log"):
            return run_workflow(device, mode, images, log)

    result = run_qualification_case(execute)
    log("result", result)
    print(wiring["slot"], result["status"], result.get("reason", ""), flush=True)
    return result


def run_simulator_sequence(directory, wiring, images, steps):
    """Keep cases ordered within a slot and preserve the existing evidence layout."""
    directory.mkdir()
    case_names = [point or workflow for workflow, point in steps]

    def execute_case(case):
        """Keep each simulator case in its own evidence directory."""
        print(wiring["slot"], case, flush=True)
        return run_single_case(directory / case, wiring, case, images)

    cases = run_ordered_steps("simulator", case_names, execute_case)
    skip_reason = "Earlier invalid case"
    for result in cases.values():
        if result.get("recovery_error"):
            skip_reason = "USB recovery failed. Requalify this slot before reuse."
        if result["status"] == "skipped":
            result["reason"] = skip_reason
    return dict(status=summarize_run_status(cases), cases=cases)


def parse_arguments(arguments=None):
    """Read the requested workflow, enabled slots, cut points and kit path."""
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "mode",
        choices=["health", "provision", "control", "interrupt", "regression"],
        nargs="?",
        default="health",
    )
    parser.add_argument("--slots", nargs="+", type=int)
    parser.add_argument(
        "--points",
        nargs="+",
        choices=INTERRUPTION_POINTS,
        default=list(INTERRUPTION_POINTS),
    )
    parser.add_argument(
        "--kit",
        type=Path,
        default=KIT_DIR,
    )
    args = parser.parse_args(arguments)
    try:
        args.slots = select_slots(BENCH, args.slots)
    except ValueError as error:
        parser.error(str(error))
    return args


def discover_slot_wiring(args, log):
    """Wait for the bench and check that each selected slot maps to its own ports."""
    select_slots(BENCH, args.slots)
    for retry_index in range(BENCH["max_bench_discovery_attempts"]):
        try:
            bench_info = send_request(BENCH["bench_api_port"], "bench/info", log)
            break
        except OSError:
            if retry_index + 1 == BENCH["max_bench_discovery_attempts"]:
                raise
            time.sleep(SECONDS["default_poll_interval"])
    require_valid_setup(bench_info["time_scale"] in (1, 5), "Unexpected time scale")
    require_valid_setup(len(args.points) == len(set(args.points)), "Duplicate points")
    rows = bench_info["wiring"]
    for key in (
        "slot",
        "serial",
        "api_port",
        "console_port",
        "usb_port",
        "pdu_outlet",
    ):
        require_valid_setup(
            len({row[key] for row in rows}) == len(rows) == bench_info["slots"],
            "Ambiguous wiring: " + key,
        )
    wiring = {row["slot"]: row for row in rows}
    require_valid_setup(
        set(args.slots) <= wiring.keys(),
        "Invalid slots",
    )
    require_valid_setup(
        all(
            wiring[slot]["pdu_outlet"] == wiring[slot]["usb_port"] == slot
            and wiring[slot]["console_port"] == BENCH["serial_console_port_base"] + slot
            and wiring[slot]["api_port"] == BENCH["device_api_port_base"] + slot
            for slot in args.slots
        ),
        "Check quarantine wiring",
    )
    return wiring


def load_firmware_images(args, log):
    """Verify the images needed for the selected workflow before touching any device."""
    versions = {
        "health": [],
        "provision": [BASELINE_FW],
        "control": [BASELINE_FW, CANDIDATE_FW],
    }
    versions["interrupt"] = versions["regression"] = versions["control"]
    images = {
        version: FirmwareImage.load_verified(args.kit / "firmware", version)
        for version in versions[args.mode]
    }
    log("verified images", {version: image.digest for version, image in images.items()})
    return images


def run_selected_slots(args, root, wiring, images):
    """Run slots concurrently while keeping the tests on each device sequential."""

    def execute_slot(slot):
        """Run one authorized slot with its own log directory and verified wiring."""
        directory = root / f"slot-{slot}"
        if args.mode == "interrupt":
            steps = [("interrupt", point) for point in args.points]
        elif args.mode == "regression":
            # Simulator control and interruption workflows provision internally.
            steps = build_regression_steps()
        else:
            return run_single_case(directory, wiring[slot], args.mode, images)
        return run_simulator_sequence(directory, wiring[slot], images, steps)

    return run_selected_devices("simulator", BENCH, execute_slot, args.slots)


def main():
    """Run qualification and save the summary and unmodified bench journal."""
    args = parse_arguments()
    root = RUNS_DIR / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    root.mkdir(parents=True)
    print(root, flush=True)
    log = create_event_logger(root / "bench.jsonl")
    report = dict(mode=args.mode, slots={})
    try:
        wiring = discover_slot_wiring(args, log)
        images = load_firmware_images(args, log)
        report["slots"] = run_selected_slots(args, root, wiring, images)
    except Exception as error:
        report["setup_error"] = repr(error)
        print(repr(error))
    try:
        (root / "bench-journal.json").write_bytes(download_bench_journal())
    except Exception as error:
        report["journal_error"] = repr(error)
    has_error = "setup_error" in report or "journal_error" in report
    report["status"] = summarize_run_status(report["slots"], has_error)
    try:
        write_report(
            root,
            "simulator",
            args.mode,
            report["status"],
            collect_simulator_case_records(report),
            reason=report.get("setup_error") or report.get("journal_error", ""),
        )
    except (OSError, InvalidTest) as error:
        report["report_error"] = str(error)
        report["status"] = summarize_run_status(report["slots"], True)
    (root / "summary.json").write_text(json.dumps(report, indent=2))
    return EXIT_CODES[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
