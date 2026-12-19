"""Verify fallback and bank persistence through the shared device interface."""

import unittest
from unittest.mock import Mock

from configuration import (
    CANDIDATE_FW,
)
from harness.device_contract import (
    DeviceBackend,
    InvalidTest,
    ProductFailure,
)
from harness.firmware_workflows import run_power_cut_test
from tests.fixtures.device_snapshots import make_boot_snapshot


class FirmwareInterruptionTests(unittest.TestCase):
    """Verify the safety rules for interrupted firmware updates."""

    def setUp(self):
        """Prepare an isolated device mock for each test."""
        self.mock_device = Mock(spec=DeviceBackend)
        self.candidate = Mock(version=CANDIDATE_FW)
        self.mock_device.interrupt_firmware_update.return_value = dict(
            state="writing", progress=52
        )
        self.mock_device.wait_until_ready.return_value = make_boot_snapshot()

    def simulate_power_cut(self, cut_point="layout"):
        """Run one power interruption against the mock device."""
        return run_power_cut_test(
            self.mock_device,
            make_boot_snapshot(),
            self.candidate,
            cut_point,
            Mock(),
        )

    def test_safe_old_bank_across_two_boots(self):
        """Confirm that the old bank remains bootable across two boots."""
        self.simulate_power_cut()
        self.mock_device.interrupt_firmware_update.assert_called_once_with(
            self.candidate, "layout", "B"
        )
        self.assertEqual(self.mock_device.wait_until_ready.call_count, 2)

    def test_unfinished_write_not_activated(self):
        """Fail if the device boots the target during an incomplete write."""
        self.mock_device.wait_until_ready.return_value = make_boot_snapshot("B")
        with self.assertRaises(ProductFailure):
            self.simulate_power_cut()

    def test_valid_new_bank_at_reboot(self):
        """Allow a valid updated bank at the reboot transition."""
        self.mock_device.interrupt_firmware_update.return_value = dict(
            state="rebooting", progress=100
        )
        self.mock_device.wait_until_ready.return_value = make_boot_snapshot("B")
        self.simulate_power_cut("reboot")

    def test_damaged_fallback_bank_fails(self):
        """Reject a damaged fallback image after interruption."""
        self.mock_device.wait_until_ready.return_value = make_boot_snapshot(
            fallback_state="incomplete"
        )
        with self.assertRaises(ProductFailure):
            self.simulate_power_cut()

    def test_pending_flags_after_second_boot_fail(self):
        """Require clean boot flags after an interrupted update stabilizes."""
        for flag in ("bootcount", "upgrade_available"):
            with self.subTest(flag=flag):
                final = make_boot_snapshot()
                final["diag"]["boot_env"][flag] = 1
                self.mock_device.wait_until_ready.side_effect = [
                    make_boot_snapshot(),
                    final,
                ]
                with self.assertRaisesRegex(ProductFailure, "Pending boot flags"):
                    self.simulate_power_cut()

    def test_second_boot_fallback_damage_fails(self):
        """Detect a fallback bank lost only on the second candidate boot."""
        self.mock_device.interrupt_firmware_update.return_value = dict(
            state="rebooting", progress=100
        )
        self.mock_device.wait_until_ready.side_effect = [
            make_boot_snapshot("B"),
            make_boot_snapshot("B", "incomplete"),
        ]
        with self.assertRaisesRegex(ProductFailure, "Original firmware bank"):
            self.simulate_power_cut("reboot")

    def test_missed_cut_is_invalid(self):
        """Treat a missed power cut as invalid and skip boot assertions."""
        self.mock_device.interrupt_firmware_update.side_effect = InvalidTest("window")
        with self.assertRaises(InvalidTest):
            self.simulate_power_cut()
        self.mock_device.wait_until_ready.assert_not_called()
