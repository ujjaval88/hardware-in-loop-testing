"""Verify common orchestration with fake operations and no external equipment."""

import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import Mock, patch

from configuration import BASELINE_FW, CANDIDATE_FW, INTERRUPTION_POINTS
from harness.__main__ import parse_arguments, run_selected_slots
from harness.device_contract import DeviceReadyTimeout, InvalidTest, ProductFailure
from harness.firmware_workflows import run_workflow
from harness.runner import (
    build_regression_steps,
    run_ordered_steps,
    run_qualification_case,
    run_selected_devices,
    summarize_run_status,
)
from harness.simulator_config import BENCH
from run_all import main, parse_qualification_arguments


class QualificationRunnerTests(unittest.TestCase):
    """Check ordering, failure isolation and dispatch for both bench types."""

    def setUp(self):
        """Provide a fixed synthetic slot policy independent of the user's bench."""
        self.bench = dict(enabled_device_slots=[1, 2, 4], quarantined_device_slots=[3])

    def test_simulator_slots_overlap(self):
        """Require all three simulator jobs to start before any job completes."""
        ready = Barrier(3, timeout=5)

        def execute(slot):
            """Wait for the other slots to prove concurrent scheduling."""
            ready.wait()
            return {"status": "failed" if slot == 2 else "passed"}

        results = run_selected_devices("simulator", self.bench, execute)
        self.assertEqual(list(results), [1, 2, 4])
        self.assertEqual(summarize_run_status(results), "failed")

    def test_physical_stop_on_nonpass(self):
        """Keep later physical targets untouched after failed or uncertain writes."""
        for status in ("failed", "invalid"):
            with self.subTest(status=status):
                operation = Mock(side_effect=[{"status": "passed"}, {"status": status}])
                results = run_selected_devices("physical", self.bench, operation)
                self.assertEqual(
                    [call.args[0] for call in operation.call_args_list], [1, 2]
                )
                self.assertEqual(results[4]["status"], "skipped")
                self.assertEqual(summarize_run_status(results), status)

    def test_no_partial_dispatch_for_quarantined_request(self):
        """Reject the entire selection before constructing a single adapter."""
        for backend in ("simulator", "physical"):
            operation = Mock()
            with self.assertRaises(ValueError):
                run_selected_devices(backend, self.bench, operation, [1, 3])
            operation.assert_not_called()

    def test_failure_precedence_and_no_retries(self):
        """Keep a product failure visible when another case lacks evidence."""
        defect = Mock(side_effect=ProductFailure("bank"))
        uncertain = Mock(side_effect=InvalidTest("power"))
        results = {
            1: run_qualification_case(defect),
            2: run_qualification_case(uncertain),
        }
        self.assertEqual(results[2]["status"], "invalid")
        self.assertEqual(summarize_run_status(results, has_error=True), "failed")
        defect.assert_called_once()
        uncertain.assert_called_once()

    def test_regression_order(self):
        """The plan must exercise the same control, cut points and final restore."""
        simulator = build_regression_steps()
        self.assertEqual(simulator[0], ("control", None))
        self.assertEqual(
            [point for _, point in simulator[1:-1]], list(INTERRUPTION_POINTS)
        )
        self.assertEqual(simulator[-1], ("provision", None))

    def test_simulator_regression_stops_at_invalid_case(self):
        """Continue after a product failure but stop when evidence becomes unreliable."""
        with (
            patch.dict(BENCH, self.bench),
            TemporaryDirectory() as folder,
            redirect_stdout(StringIO()),
            patch(
                "harness.__main__.run_single_case",
                side_effect=[{"status": "failed"}, {"status": "invalid"}],
            ) as execute,
        ):
            args = parse_arguments(["regression", "--slots", "1"])
            results = run_selected_slots(args, Path(folder), {1: {"slot": 1}}, {})
            self.assertEqual(results[1]["status"], "failed")
            statuses = [case["status"] for case in results[1]["cases"].values()]
            self.assertEqual(
                statuses, ["failed", "invalid"] + ["skipped"] * len(INTERRUPTION_POINTS)
            )
            self.assertEqual(
                [call.args[2] for call in execute.call_args_list],
                ["control", next(iter(INTERRUPTION_POINTS))],
            )

    def test_simulator_cli_routing(self):
        """Verify default sweep and explicit workflows without starting Docker."""
        point = next(iter(INTERRUPTION_POINTS))
        for flags, expected in [
            ([], ["interrupt"]),
            (["--health"], ["health"]),
            (["--control", "1"], ["control", "--slots", "1"]),
            (
                ["--interrupt", "1", "--point", point],
                ["interrupt", "--slots", "1", "--points", point],
            ),
            (["--qualify", "regression"], ["regression"]),
        ]:
            with (
                self.subTest(flags=flags),
                patch.dict(BENCH, self.bench),
                patch(
                    "sys.argv", ["run_all.py", ".", "--backend", "simulator", *flags]
                ),
                patch("run_all.run_offline_checks"),
                patch(
                    "run_all.start_simulator_and_run_harness", return_value=0
                ) as launch,
            ):
                self.assertEqual(main(), 0)
                self.assertEqual(launch.call_args.args[1], expected)

    def test_simulator_rejects_unsafe_options(self):
        """Block quarantined, offline-write and mixed-backend commands before launch."""
        with patch.dict(BENCH, self.bench), redirect_stderr(StringIO()):
            for flags in (
                ["--provision", "3"],
                ["--offline", "--control", "1"],
                ["--health", "--inventory", "lab.json"],
            ):
                with self.subTest(flags=flags), self.assertRaises(SystemExit):
                    parse_qualification_arguments(["--backend", "simulator", *flags])

    def test_failed_recovery_blocks_later_slot_writes(self):
        """Preserve the original verdict and skip every write after failed USB repair."""
        images = {BASELINE_FW: Mock(), CANDIDATE_FW: Mock()}
        for error, verdict in [
            (ProductFailure("panic"), "failed"),
            (DeviceReadyTimeout("timeout"), "invalid"),
        ]:
            with (
                self.subTest(verdict=verdict),
                patch(
                    "harness.firmware_workflows.provision_baseline",
                    side_effect=[{}, InvalidTest("USB offline")],
                ) as provision,
                patch(
                    "harness.firmware_workflows.run_prepared_update", side_effect=error
                ),
            ):
                log = Mock()

                def execute(mode):
                    """Exercise the real workflow and runner with mocked hardware."""
                    return run_qualification_case(
                        run_workflow, Mock(), mode, images, log
                    )

                results = run_ordered_steps(
                    "simulator", ["control", "provision"], execute
                )
                self.assertEqual(results["control"]["status"], verdict)
                self.assertEqual(results["control"]["reason"], str(error))
                self.assertIn("USB offline", results["control"]["recovery_error"])
                self.assertEqual(results["provision"]["status"], "skipped")
                self.assertEqual(provision.call_count, 2)
                log.assert_called_with(
                    "recovery error", results["control"]["recovery_error"]
                )
