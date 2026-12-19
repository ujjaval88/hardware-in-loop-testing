"""Run offline checks and qualify the supplied simulator."""

import argparse
import os
import subprocess
import sys
from pathlib import Path

from configuration import (
    KIT_DIR,
    PROJECT_DIR,
    RUNS_DIR,
    SETTINGS,
)
from harness.runner import simulator_arguments


def parse_qualification_arguments(arguments):
    """Reject unsupported live hardware before launching the simulator."""
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument(
        "kit_directory",
        nargs="?",
        default=KIT_DIR,
        type=Path,
        help="Path to the supplied rc7-kit directory",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Run only unit tests and Golden Dataset analysis",
    )
    parser.add_argument(
        "--backend",
        choices=("simulator", "physical"),
        default=SETTINGS["device_backend"],
        help="Override device_backend for this run",
    )
    workflow_group = parser.add_mutually_exclusive_group()
    workflow_group.add_argument(
        "--health",
        action="store_true",
        help="Check the selected bench",
    )
    workflow_group.add_argument(
        "--provision",
        type=int,
        metavar="SLOT",
        help="Restore one selected device from the approved USB baseline",
    )
    workflow_group.add_argument(
        "--control",
        type=int,
        metavar="SLOT",
        help="Update one provisioned device, cold boot and roll back",
    )
    workflow_group.add_argument(
        "--interrupt",
        type=int,
        metavar="SLOT",
        help="Interrupt one update at an approved point",
    )
    workflow_group.add_argument(
        "--qualify",
        choices=("provision", "control", "interrupt", "regression"),
        help="Run a workflow or full firmware regression on all enabled slots",
    )
    parser.add_argument("--point", help="Named qualification interruption point")
    options = parser.parse_args(arguments)
    is_interruption = options.interrupt is not None or options.qualify == "interrupt"
    if is_interruption != (options.point is not None) or options.point == "":
        parser.error("Specify --point NAME only and always for interruption tests")
    options.workflow = options.qualify
    options.slot = None
    for name in ("provision", "control", "interrupt"):
        if getattr(options, name) is not None:
            options.workflow = name
            options.slot = getattr(options, name)
    if options.health:
        options.workflow = "health"
    if options.offline:
        if options.workflow:
            parser.error("Offline mode does not accept bench commands")
        return options
    if options.backend != "simulator":
        parser.error(
            "Physical integration requires a lab driver. Use --offline for mock tests."
        )
    if options.workflow:
        from harness.__main__ import parse_arguments

        parse_arguments(simulator_arguments(options))
    return options


def run_offline_checks(kit_directory):
    """Stop before touching the bench if unit tests or dataset analysis fail."""
    unit_tests = [sys.executable, "-m", "unittest", "discover", "-s", "tests"]
    dataset_analysis = [
        sys.executable,
        "-m",
        "golden.analyze",
        "--data",
        str(kit_directory / "golden"),
        "--out",
        str(RUNS_DIR / "golden-rerun"),
    ]
    subprocess.run(unit_tests, cwd=PROJECT_DIR, check=True)
    subprocess.run(dataset_analysis, cwd=PROJECT_DIR, check=True)


def start_simulator_and_run_harness(kit_directory, harness_arguments):
    """Start the local simulator and return the selected workflow's exit code."""
    from harness.__main__ import parse_arguments as parse_harness_arguments
    from harness.simulator_config import BENCH

    # Validate the entire slot selection before starting Docker.
    parse_harness_arguments(harness_arguments)

    if os.name == "nt":
        # Docker and the harness must both receive the Linux path to the same kit.
        wsl = ["wsl", "-d", BENCH["wsl_distribution_name"]]
        simulator_kit_path = subprocess.check_output(
            wsl + ["--", "wslpath", "-a", kit_directory.as_posix()], text=True
        ).strip()
        shell_command = wsl + ["-u", "root", "--", "bash"]
        python_command = wsl + ["--", "python3"]
    else:
        simulator_kit_path = str(kit_directory)
        shell_command = ["bash"]
        python_command = [sys.executable]

    time_scale = str(BENCH["simulator_time_scale"])
    start_bench = shell_command + ["start-bench.sh", simulator_kit_path, time_scale]
    subprocess.run(start_bench, cwd=PROJECT_DIR, check=True)

    run_harness = python_command + [
        "-m",
        "harness",
        *harness_arguments,
        "--kit",
        simulator_kit_path,
    ]
    verdict = subprocess.call(run_harness, cwd=PROJECT_DIR)
    if verdict not in (0, 1, 2):
        raise subprocess.CalledProcessError(verdict, run_harness)
    return verdict


def main():
    """Reserve exit 1 for a product failure reported by the live harness."""
    try:
        return launch_qualification()
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        print(f"Invalid qualification setup: {error}", file=sys.stderr)
        return 2


def launch_qualification():
    """Route the bench-only launcher or run the standard qualification sequence."""
    arguments = sys.argv[1:]
    # The Windows bench launcher forwards its remaining arguments to the harness.
    if arguments and arguments[0] == "--hil":
        return start_simulator_and_run_harness(
            KIT_DIR.resolve(strict=True), arguments[1:]
        )

    options = parse_qualification_arguments(arguments)
    run_offline_checks(options.kit_directory.resolve(strict=True))
    if options.offline:
        return 0
    return start_simulator_and_run_harness(
        options.kit_directory.resolve(strict=True), simulator_arguments(options)
    )


if __name__ == "__main__":
    sys.exit(main())
