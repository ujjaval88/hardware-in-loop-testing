"""Exercise USB provisioning through the shared recovery contract."""

import unittest
from unittest.mock import Mock, call

from configuration import BASELINE_FW
from harness.device_contract import FirmwareImage, InvalidTest, RecoveryBackend
from harness.firmware_workflows import provision_baseline
from tests.fixtures.device_snapshots import make_baseline_snapshot


class ProvisioningTests(unittest.TestCase):
    """Require a persistent known-good baseline before firmware qualification."""

    def setUp(self):
        """Prepare two independent boot observations for one recovery attempt."""
        self.device = Mock(spec=RecoveryBackend)
        self.image = FirmwareImage(BASELINE_FW, b"baseline", "fixture")
        self.first = make_baseline_snapshot()
        self.second = make_baseline_snapshot()
        self.device.wait_until_ready.side_effect = [self.first, self.second]

    def test_baseline_requires_two_verified_boots(self):
        """Restore once, power cycle once and return the second verified state."""
        result = provision_baseline(self.device, self.image)
        self.assertIs(result, self.second)
        self.assertEqual(
            self.device.mock_calls,
            [
                call.restore_via_usb(self.image),
                call.wait_until_ready(),
                call.cycle_power(),
                call.wait_until_ready(),
            ],
        )

    def test_calibration_change_stops_provisioning(self):
        """Reject a changed calibration before proceeding to the second boot."""
        self.first["info"]["calibration_id"] = "changed"
        with self.assertRaisesRegex(InvalidTest, "calibration"):
            provision_baseline(self.device, self.image, make_baseline_snapshot())
        self.device.cycle_power.assert_not_called()

    def test_second_boot_requires_both_valid_banks(self):
        """Invalidate the baseline if the inactive image is lost on restart."""
        self.second["diag"]["slots"]["B"]["state"] = "incomplete"
        with self.assertRaisesRegex(InvalidTest, "banks"):
            provision_baseline(self.device, self.image)
        self.device.restore_via_usb.assert_called_once_with(self.image)
