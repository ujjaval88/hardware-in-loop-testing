"""Verify simulator transport, USB recovery and bench instrumentation."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

from configuration import BASELINE_FW, CANDIDATE_FW
from harness.device_contract import (
    DeviceReadyTimeout,
    FirmwareImage,
    InvalidTest,
    ProductFailure,
)
from harness.firmware_workflows import run_workflow
from harness.simulator_adapter import SimulatorDeviceAdapter
from harness.simulator_config import BENCH, ENABLED_SLOTS


class SimulatorAdapterTests(unittest.TestCase):
    """Check setup validation, recovery and evidence handling without hardware."""

    def setUp(self):
        """Prepare an isolated simulated device for each test."""
        slot = BENCH["enabled_device_slots"][0]
        self.device = SimulatorDeviceAdapter(
            dict(usb_port=slot, pdu_outlet=slot, slot=slot), Mock()
        )
        self.device.verify_power_and_link = Mock()
        self.device.cycle_power = Mock()
        self.device.set_recovery_strap = Mock()
        self.image = FirmwareImage(BASELINE_FW, b"data", "mock")

    @patch("harness.simulator_adapter.time.sleep")
    def test_wait_for_done_at_full_progress(self, mock_sleep):
        """Wait for flash completion even when progress already reads 100 percent."""
        for dfu_identifier in ["SIMLM-DFU", "SIMLM-DFU (download mode)"]:
            running = {"flash": {"state": "running", "progress": 100}}
            self.device.bench_request = Mock(
                side_effect=[
                    {"device": dfu_identifier},
                    running,
                    running,
                    {"flash": {"state": "done", "version": BASELINE_FW, "error": None}},
                    {"device": None},
                ]
            )
            self.device.restore_via_usb(self.image)
            self.assertEqual(self.device.bench_request.call_count, 5)

    def test_release_strap_after_flash_failure(self):
        """Release the recovery strap even if the flash job fails."""
        self.device.bench_request = Mock(
            side_effect=[
                {"device": "SIMLM-DFU"},
                {"flash": {"state": "running"}},
                {"flash": {"state": "failed"}},
            ]
        )
        with self.assertRaises(InvalidTest):
            self.device.restore_via_usb(self.image)
        self.assertEqual(
            self.device.set_recovery_strap.call_args_list, [call(True), call(False)]
        )
        self.device.cycle_power.assert_called_once()

    def test_on_with_off_state_current_is_invalid(self):
        """Reject an outlet reporting on when measured current is negligible."""
        slot = BENCH["enabled_device_slots"][0]
        device = SimulatorDeviceAdapter(
            dict(usb_port=slot, pdu_outlet=slot, slot=slot), Mock()
        )
        device.bench_request = Mock(
            return_value={
                "state": "on",
                "current_a": BENCH["minimum_powered_on_current_amps"] / 10,
            }
        )
        with self.assertRaisesRegex(InvalidTest, "Insufficient outlet"):
            device.verify_power_and_link()

    def test_partial_serial_reply_survives_timeout(self):
        """Recognize fragmented prompts and retain raw bytes even on disconnect."""
        self.device.serial_socket = Mock()
        self.device.serial_socket.recv.side_effect = [
            b"bootco",
            TimeoutError(),
            b"unt=1 sim",
            b"lm:~# ",
            b"",
        ]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "serial.log"
            self.device._record_serial_output(path)
            self.assertEqual(path.read_bytes(), b"bootcount=1 simlm:~# ")
        self.assertTrue(self.device.console_reply.is_set())
        self.assertTrue(self.device.serial_disconnected.is_set())

    @patch("harness.simulator_adapter.time.sleep")
    def test_reboot_requires_disconnect(self, sleep):
        """Ignore stale idle status until the device drops its connection."""
        self.device.device_request = Mock(
            side_effect=[{"state": "idle"}, OSError(), {"state": "idle"}]
        )
        self.device.read_ready_snapshot = Mock()
        self.device.wait_until_ready(expect_reboot=True)
        self.assertEqual(self.device.device_request.call_count, 3)
        self.device.read_ready_snapshot.assert_called_once()

    def test_serial_disconnect_invalidates_run(self):
        """Prevent a pass when serial evidence is lost."""
        self.device.serial_disconnected.set()
        with self.assertRaises(InvalidTest):
            self.device.check_serial_connection()

    @patch("harness.firmware_workflows.provision_baseline")
    @patch(
        "harness.firmware_workflows.run_prepared_update",
        side_effect=DeviceReadyTimeout("unreachable"),
    )
    def test_recovery_cannot_erase_timeout(
        self, run_prepared_update, provision_baseline
    ):
        """Keep the original timeout after successful cleanup."""
        with self.assertRaises(DeviceReadyTimeout):
            run_workflow(
                Mock(),
                "control",
                {BASELINE_FW: self.image, CANDIDATE_FW: Mock()},
                Mock(),
            )
        self.assertEqual(provision_baseline.call_count, 2)

    def test_quarantined_slot_is_excluded(self):
        """Exclude all configured holds from simulator operations."""
        self.assertTrue(
            set(ENABLED_SLOTS).isdisjoint(BENCH["quarantined_device_slots"])
        )

    def test_repeated_panic_with_power_is_failure(self):
        """Classify repeated mount panics as a failure after checking bench power."""
        slot = BENCH["enabled_device_slots"][0]
        adapter = SimulatorDeviceAdapter(
            dict(slot=slot, pdu_outlet=slot, usb_port=slot), Mock()
        )
        adapter.verify_power_and_link = Mock()
        adapter.monitoring_boot = True
        adapter.post_cut_log.extend(
            b"end Kernel panic - not syncing: VFS: Unable to mount root fs on"
            * BENCH["boot_loop_panic_threshold"]
        )
        with self.assertRaises(ProductFailure):
            adapter.wait_until_ready()
        adapter.verify_power_and_link.assert_called_once()
        self.assertFalse(adapter.monitoring_boot)

    def test_reject_incorrect_image_checksum(self):
        """Reject firmware whose bytes do not match the supplied checksum."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / f"simlm-{BASELINE_FW}.img").write_bytes(b"bad")
            (root / f"simlm-{BASELINE_FW}.img.sha256").write_text("wrong")
            with self.assertRaises(InvalidTest):
                FirmwareImage.load_verified(root, BASELINE_FW)
