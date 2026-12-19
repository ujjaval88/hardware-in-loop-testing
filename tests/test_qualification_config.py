"""Check qualification settings without connecting to the simulator."""

import subprocess
import unittest
from contextlib import redirect_stderr
from copy import deepcopy
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from configuration import (
    KIT_DIR,
    PROJECT_DIR,
    SETTINGS,
    default_kit_directory,
    validate_power_cut_points,
    validate_qualification_settings,
)
from harness.__main__ import parse_arguments
from run_all import main, parse_qualification_arguments


class QualificationLauncherTests(unittest.TestCase):
    """Check kit path selection and the order of offline and live operations."""

    def test_environment_path_overrides_json_directory(self):
        """Use the configured project directory when the shell override is empty."""
        settings = {"kit_directory": "example-kit"}
        with patch.dict("os.environ", RC7_KIT=""):
            self.assertEqual(
                default_kit_directory(settings), PROJECT_DIR / "example-kit"
            )
        with patch.dict("os.environ", RC7_KIT="other-kit"):
            self.assertEqual(
                default_kit_directory(settings), Path("other-kit").resolve()
            )

    @patch.dict(SETTINGS, device_backend="physical")
    def test_unconfigured_hardware_never_falls_back_to_simulator(self):
        """Require a deliberate simulator override when physical hardware is unavailable."""
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            parse_qualification_arguments(["--qualify", "regression"])
        self.assertEqual(
            parse_qualification_arguments(["--backend", "simulator"]).backend,
            "simulator",
        )

    @patch.dict(SETTINGS, device_backend="physical")
    def test_offline_mode_skips_simulator(self):
        """Confirm that offline verification does not start Docker."""
        with (
            patch("sys.argv", ["run_all.py", str(PROJECT_DIR), "--offline"]),
            patch("run_all.run_offline_checks") as offline_checks,
            patch("run_all.start_simulator_and_run_harness") as live_run,
        ):
            self.assertEqual(main(), 0)
            offline_checks.assert_called_once_with(PROJECT_DIR)
            live_run.assert_not_called()

    @patch.dict("run_all.SETTINGS", device_backend="simulator")
    def test_failed_offline_checks_stop_qualification(self):
        """Prevent a live run when an earlier check fails."""
        for command in ("unittest", "golden.analyze"):
            with (
                self.subTest(command=command),
                patch("sys.argv", ["run_all.py", str(PROJECT_DIR)]),
                patch(
                    "run_all.subprocess.run",
                    side_effect=([None] if command == "golden.analyze" else [])
                    + [subprocess.CalledProcessError(1, command)],
                ),
                patch("run_all.start_simulator_and_run_harness") as live_run,
                redirect_stderr(StringIO()) as errors,
            ):
                self.assertEqual(main(), 2)
                self.assertIn(command, errors.getvalue())
                live_run.assert_not_called()

    def test_startup_failure_is_invalid(self):
        """Classify missing tools and failed bench startup as setup faults."""
        for error in (
            FileNotFoundError("wsl"),
            subprocess.CalledProcessError(1, "start-bench.sh"),
        ):
            with (
                self.subTest(error=error),
                patch(
                    "sys.argv",
                    ["run_all.py", str(PROJECT_DIR), "--backend", "simulator"],
                ),
                patch("run_all.run_offline_checks"),
                patch("run_all.subprocess.check_output", return_value="/kit"),
                patch("run_all.subprocess.run", side_effect=error),
                patch("run_all.subprocess.call") as harness,
                redirect_stderr(StringIO()) as errors,
            ):
                self.assertEqual(main(), 2)
                self.assertIn("Invalid qualification setup", errors.getvalue())
                harness.assert_not_called()

    def test_harness_verdict_is_preserved(self):
        """Pass through product verdicts and reject unexpected process exits."""
        for code, expected in [(0, 0), (1, 1), (2, 2), (127, 2)]:
            with (
                self.subTest(code=code),
                patch(
                    "sys.argv",
                    ["run_all.py", str(PROJECT_DIR), "--backend", "simulator"],
                ),
                patch("run_all.run_offline_checks"),
                patch("run_all.subprocess.check_output", return_value="/kit"),
                patch("run_all.subprocess.run"),
                patch("run_all.subprocess.call", return_value=code),
                redirect_stderr(StringIO()),
            ):
                self.assertEqual(main(), expected)

    @patch.dict("run_all.SETTINGS", device_backend="simulator")
    def test_explicit_kit_directory_overrides_default(self):
        """Keep the configured default and allow an explicit kit location."""
        self.assertEqual(parse_qualification_arguments([]).kit_directory, KIT_DIR)
        self.assertEqual(
            parse_qualification_arguments(["alternate"]).kit_directory,
            Path("alternate"),
        )
        self.assertEqual(parse_arguments([]).kit, KIT_DIR)
        self.assertEqual(str(parse_arguments(["--kit", "alternate"]).kit), "alternate")


class QualificationValidationTests(unittest.TestCase):
    """Reject settings that could invalidate qualification results."""

    def test_invalid_backend_configuration(self):
        """Reject unknown backends and missing inventory path values."""
        for field, value in (
            ("device_backend", "typo"),
            ("physical_bench_configuration", " "),
            ("simulator_bench_configuration", ""),
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate_qualification_settings({**SETTINGS, field: value})

    def test_reject_unsafe_simulator_trigger(self):
        """Prevent trigger names from escaping the run directory."""
        with self.assertRaises(ValueError):
            validate_power_cut_points(
                {"../escape": {"update_phase": "writing", "progress_percent": 20}}
            )

    def test_shared_duration_validation(self):
        """Reject outages that cannot be represented exactly on the lab controller."""
        for seconds in (0, -1, True, 0.0005):
            settings = deepcopy(SETTINGS)
            settings["timing_seconds"]["power_cut_duration"] = seconds
            with self.subTest(seconds=seconds), self.assertRaises(ValueError):
                validate_qualification_settings(settings)

    def test_shared_progress_validation(self):
        """Keep writing cuts inside the write and final phase cuts at 100 percent."""
        for phase, progress in [
            ("writing", 0),
            ("writing", 100),
            ("verifying", 95),
            ("rebooting", 99),
        ]:
            with (
                self.subTest(phase=phase, progress=progress),
                self.assertRaises(ValueError),
            ):
                validate_power_cut_points(
                    {"point": dict(update_phase=phase, progress_percent=progress)}
                )

    def test_reject_invalid_analysis_and_release_settings(self):
        """Reject invalid bootstrap counts and duplicate versions."""
        for section, setting_name, invalid_value in [
            ("golden_dataset_analysis", "bootstrap_sample_count", 0),
            (
                "candidate_release",
                "model_version",
                SETTINGS["baseline_release"]["model_version"],
            ),
        ]:
            settings = deepcopy(SETTINGS)
            settings[section][setting_name] = invalid_value
            with self.subTest(setting_name=setting_name), self.assertRaises(ValueError):
                validate_qualification_settings(settings)
