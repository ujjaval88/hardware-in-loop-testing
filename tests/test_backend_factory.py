"""Verify backend selection without opening sockets or running lab tools."""

import unittest
from unittest.mock import Mock, patch

from configuration import SETTINGS
from harness.backend_factory import create_device, select_slots
from harness.device_contract import InvalidTest
from harness.simulator_adapter import SimulatorDeviceAdapter
from harness.simulator_config import BENCH


class BackendFactoryTests(unittest.TestCase):
    """Exercise the factory with independent simulator and physical inventories."""

    def setUp(self):
        """Provide a synthetic policy independent of local hardware."""
        self.inventory = dict(
            enabled_device_slots=[1, 2, 4], quarantined_device_slots=[3]
        )
        self.slot = BENCH["enabled_device_slots"][0]
        self.wiring = dict(slot=self.slot, pdu_outlet=self.slot, usb_port=self.slot)

    def test_slot_selection_order(self):
        """Preserve the configured order and the order of an explicit subset."""
        self.inventory["enabled_device_slots"] = [4, 1, 2]
        self.assertEqual(select_slots(self.inventory), (4, 1, 2))
        self.assertEqual(select_slots(self.inventory, [2, 4]), (2, 4))

    def test_reject_entire_unsafe_selection(self):
        """Never silently drop a bad slot or repeat a requested operation."""
        for slots in ([], [True], [1, 1], [1, 3], [1, 9], ["1"]):
            with self.subTest(slots=slots), self.assertRaises(ValueError):
                select_slots(self.inventory, slots)

    @patch.dict(SETTINGS, device_backend="simulator")
    def test_configured_simulator(self):
        """Construct a simulator without a physical inventory or controller."""
        device = create_device(self.slot, "health", wiring=self.wiring, log=Mock())
        self.assertIsInstance(device, SimulatorDeviceAdapter)

    def test_reject_mismatched_wiring(self):
        """Prevent an allowed slot from being redirected to another device."""
        with self.assertRaises(InvalidTest):
            create_device(
                self.slot,
                "control",
                backend="simulator",
                wiring=dict(self.wiring, slot=self.slot + 1),
                log=Mock(),
            )

    @patch.dict(SETTINGS, device_backend="simulator")
    def test_block_unsafe_hardware_before_io(self):
        """Reject quarantined slots, unverified inventories and absent controllers."""
        controller = Mock()
        for slot, verified, driver in [
            (3, True, controller),
            (1, False, controller),
            (1, True, None),
        ]:
            with self.subTest(slot=slot), self.assertRaises((InvalidTest, ValueError)):
                create_device(
                    slot,
                    "control",
                    backend="physical",
                    inventory=dict(self.inventory, inventory_verified=verified),
                    controller=driver,
                )
        self.assertFalse(controller.mock_calls)
