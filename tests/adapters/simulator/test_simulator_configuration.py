"""Check qualification settings without connecting to the simulator."""

import json
import unittest
from contextlib import redirect_stderr
from copy import deepcopy
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from configuration import (
    KIT_DIR,
    SETTINGS,
    validate_qualification_settings,
)
from harness.__main__ import parse_arguments
from harness.device_contract import InvalidTest
from harness.simulator_adapter import (
    SimulatorDeviceAdapter,
    download_bench_journal,
    send_request,
    simulator_url,
)
from harness.simulator_config import (
    BENCH,
    ENABLED_SLOTS,
    load_simulator_bench,
    validate_bench_settings,
)
from run_all import start_simulator_and_run_harness


class SimulatorConnectionTests(unittest.TestCase):
    """Check client connections without opening real sockets."""

    def test_api_and_journal_use_configured_host_and_scheme(self):
        """Use the configured host and scheme for API requests and raw journal downloads."""
        with (
            patch.dict(
                BENCH,
                host_address="bench.test",
                http_scheme="https",
                bench_api_port=8443,
            ),
            patch("harness.simulator_adapter.urlopen") as mock_urlopen,
        ):
            http_response = mock_urlopen.return_value.__enter__.return_value
            http_response.status = 200
            http_response.read.return_value = b"{}"
            send_request(8101, "api/v1/info", Mock())
            self.assertEqual(
                mock_urlopen.call_args.args[0].full_url,
                "https://bench.test:8101/api/v1/info",
            )
            http_response.read.return_value = b'{"mac":"example"}\r\n'
            self.assertEqual(download_bench_journal(), http_response.read.return_value)
            self.assertEqual(
                mock_urlopen.call_args.args[0], "https://bench.test:8443/bench/journal"
            )

    def test_ipv6_brackets_apply_only_to_http_urls(self):
        """Keep IPv6 brackets in HTTP URLs and out of TCP host addresses."""
        slot = ENABLED_SLOTS[0]
        device = SimulatorDeviceAdapter(
            dict(slot=slot, usb_port=slot, pdu_outlet=slot, console_port=5000 + slot),
            Mock(),
        )
        with (
            patch.dict(BENCH, host_address="::1", http_scheme="http"),
            patch(
                "harness.simulator_adapter.socket.create_connection",
                side_effect=ConnectionRefusedError,
            ) as mock_connect,
        ):
            self.assertEqual(
                simulator_url(8000, "bench/info"), "http://[::1]:8000/bench/info"
            )
            with (
                self.assertRaises(ConnectionRefusedError),
                device.capture_serial_log(None),
            ):
                self.fail("Unexpected serial connection")
            self.assertEqual(mock_connect.call_args.args[0], ("::1", 5000 + slot))

    def test_invalid_connection_settings(self):
        """Reject unsupported schemes and hosts containing URL components."""
        for setting_name, invalid_value in [
            ("http_scheme", "file"),
            ("host_address", ""),
            ("host_address", "http://bench"),
            ("host_address", "bench:8000"),
            ("host_address", "bench/path"),
        ]:
            bench = deepcopy(BENCH)
            bench[setting_name] = invalid_value
            with (
                self.subTest(invalid_value=invalid_value),
                self.assertRaises(ValueError),
            ):
                validate_bench_settings(bench)


class SlotQuarantineTests(unittest.TestCase):
    """Keep quarantined hardware out of every stage of a run."""

    def test_reject_unsafe_slot_selections(self):
        """Reject quarantine violations, duplicates and empty selections."""
        bench = deepcopy(BENCH)
        bench["quarantined_device_slots"] = [3]
        for slots in ([1, 3], [2, 2], [], [True], [0], [-1]):
            bench["enabled_device_slots"] = slots
            with self.subTest(slots=slots), self.assertRaises(ValueError):
                validate_bench_settings(bench)

    def test_launcher_rejects_slot_three_before_startup(self):
        """Prevent a rejected selection from restarting the bench."""
        with (
            patch("run_all.subprocess.run") as mock_start_bench,
            patch.dict(
                BENCH, enabled_device_slots=[1, 2, 4], quarantined_device_slots=[3]
            ),
            redirect_stderr(StringIO()),
            self.assertRaises(SystemExit),
        ):
            start_simulator_and_run_harness(KIT_DIR, ["health", "--slots", "3"])
        mock_start_bench.assert_not_called()

    def test_simulator_quarantine_rejects_invalid_lists(self):
        """Reject missing, malformed or conflicting slot holds before startup."""
        bench = deepcopy(BENCH)
        bench["enabled_device_slots"] = [1, 2, 4]
        for slots in (None, [1], [3, 3], [3, 1], [3, True], [3, 0]):
            bench["quarantined_device_slots"] = slots
            with self.subTest(slots=slots), self.assertRaises(ValueError):
                validate_bench_settings(bench)
        bench["enabled_device_slots"] = [2, 4]
        bench["quarantined_device_slots"] = [1, 3]
        validate_bench_settings(bench)

    def test_alternate_simulator_policies(self):
        """Allow all slots or move the hold to a different slot without changing code."""
        bench = deepcopy(BENCH)
        for enabled, held in [([1, 2, 3, 4], []), ([1, 3, 4], [2])]:
            bench.update(enabled_device_slots=enabled, quarantined_device_slots=held)
            validate_bench_settings(bench)
            with (
                patch.dict(BENCH, bench),
                patch("harness.simulator_adapter.ENABLED_SLOTS", tuple(enabled)),
            ):
                self.assertEqual(list(parse_arguments(["health"]).slots), enabled)
                SimulatorDeviceAdapter(dict(slot=3, usb_port=3, pdu_outlet=3), None)
                for slot in held:
                    with self.assertRaises(InvalidTest):
                        SimulatorDeviceAdapter(
                            dict(slot=slot, usb_port=slot, pdu_outlet=slot), None
                        )

    @patch("harness.simulator_adapter.ENABLED_SLOTS", (1, 2, 4))
    def test_reject_quarantined_slot_and_reassigned_ports(self):
        """Block slot 3 and its reserved wiring."""
        slot = 1
        for wiring_override in (
            dict(slot=3),
            dict(usb_port=3),
            dict(pdu_outlet=3),
        ):
            wiring = dict(slot=slot, usb_port=slot, pdu_outlet=slot)
            with (
                self.subTest(wiring_override=wiring_override),
                self.assertRaises(InvalidTest),
            ):
                SimulatorDeviceAdapter(wiring | wiring_override, None)

    def test_separate_simulator_file(self):
        """Load an alternate simulator mapping without reading the physical inventory."""
        with TemporaryDirectory() as temp:
            path = Path(temp) / "bench.json"
            settings = dict(
                SETTINGS,
                simulator_bench_configuration=str(path),
                physical_bench_configuration="unavailable.json",
            )
            alternate = dict(
                BENCH, enabled_device_slots=[1, 3], quarantined_device_slots=[2]
            )
            path.write_text(json.dumps(alternate))
            self.assertEqual(load_simulator_bench(settings), alternate)
            self.assertNotIn("simulator_bench", SETTINGS)
            path.write_text(json.dumps(dict(alternate, quarantined_device_slots=[1])))
            with self.assertRaises(ValueError):
                load_simulator_bench(settings)

    def test_missing_simulator_file_fails_closed(self):
        """Do not substitute another bench when the simulator file is missing."""
        with TemporaryDirectory() as temp:
            settings = dict(
                SETTINGS, simulator_bench_configuration=str(Path(temp) / "missing.json")
            )
            validate_qualification_settings(settings)
            with self.assertRaises(FileNotFoundError):
                load_simulator_bench(settings)
