"""Verify setup gates and the distinction between invalid and failed verdicts."""

import unittest
from unittest.mock import Mock

from configuration import BASELINE_FW, CANDIDATE_FW
from harness.device_contract import (
    DeviceReadyTimeout,
    InvalidTest,
    ProductFailure,
)
from harness.firmware_workflows import run_workflow, verify_device_state
from tests.fixtures.device_snapshots import make_baseline_snapshot


class DevicePreflightTests(unittest.TestCase):
    """Reject unsafe setup before allowing product qualification."""

    def test_classify_setup_and_product_mismatches(self):
        """Distinguish invalid provisioning from a failed firmware assertion."""
        state = make_baseline_snapshot()
        state["diag"]["slots"]["B"]["version"] = CANDIDATE_FW
        with self.assertRaises(InvalidTest):
            verify_device_state(state, BASELINE_FW, check_both_banks=True)
        with self.assertRaises(ProductFailure):
            verify_device_state(state, CANDIDATE_FW, product_check=True)

    def test_health_timeout_never_provisions(self):
        """Keep the health check read-only when a device is unreachable."""
        device = Mock()
        device.wait_until_ready.side_effect = DeviceReadyTimeout("offline")
        with self.assertRaises(DeviceReadyTimeout):
            run_workflow(device, "health", {}, Mock())
        device.restore_via_usb.assert_not_called()

    def test_failed_preflight_blocks_flashing(self):
        """Ensure a failed bench check prevents both USB and firmware writes."""
        device = Mock()
        device.check_bench_health.side_effect = InvalidTest("no power")
        with self.assertRaises(InvalidTest):
            run_workflow(device, "control", {}, Mock())
        device.restore_via_usb.assert_not_called()
        device.start_firmware_update.assert_not_called()
