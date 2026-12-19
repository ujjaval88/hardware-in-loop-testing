"""Check controlled update and rollback behavior through the device interface."""

import unittest
from unittest.mock import Mock, call

from configuration import CANDIDATE_FW
from harness.device_contract import FirmwareImage, ProductFailure, UpdateBackend
from harness.firmware_workflows import run_prepared_update
from tests.fixtures.device_snapshots import make_baseline_snapshot, make_boot_snapshot


class FirmwareUpdateTests(unittest.TestCase):
    """Keep update safety and acceptance criteria independent of equipment."""

    def setUp(self):
        """Supply a baseline, candidate boots and rollback response in execution order."""
        self.device = Mock(spec=UpdateBackend)
        self.image = FirmwareImage(CANDIDATE_FW, b"candidate", "fixture")
        self.baseline = make_baseline_snapshot()
        self.rollback = make_baseline_snapshot()
        self.device.start_firmware_update.return_value = "B"
        self.device.wait_for_reboot.side_effect = [
            make_boot_snapshot("B"),
            self.rollback,
        ]
        self.device.wait_until_ready.return_value = make_boot_snapshot("B")

    def test_control_sequence(self):
        """Require a candidate reboot and independent cold boot before rollback."""
        result = run_prepared_update(self.device, self.baseline, self.image)
        self.assertIs(result, self.rollback)
        self.assertEqual(
            self.device.mock_calls,
            [
                call.start_firmware_update(self.image),
                call.wait_for_reboot(),
                call.cycle_power(),
                call.wait_until_ready(),
                call.request_rollback(),
                call.wait_for_reboot(),
            ],
        )

    def test_active_bank_target_stops_control(self):
        """Stop immediately when the update targets the running firmware bank."""
        self.device.start_firmware_update.return_value = "A"
        with self.assertRaisesRegex(ProductFailure, "inactive bank"):
            run_prepared_update(self.device, self.baseline, self.image)
        self.device.wait_for_reboot.assert_not_called()
        self.device.request_rollback.assert_not_called()

    def test_rollback_requires_cleared_flags(self):
        """Fail a rollback that leaves another upgrade pending."""
        self.rollback["diag"]["boot_env"]["upgrade_available"] = 1
        with self.assertRaisesRegex(ProductFailure, "Pending boot flags"):
            run_prepared_update(self.device, self.baseline, self.image)
