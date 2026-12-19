"""Apply identical workflow assertions to both concrete adapters with mocked I/O."""

import unittest
from hashlib import sha256
from inspect import signature
from unittest.mock import Mock

from configuration import (
    BASELINE_FW,
    CANDIDATE_FW,
    INTERRUPTION_POINTS,
    POWER_CUT_MS,
)
from harness.backend_factory import create_device
from harness.device_contract import (
    DeviceBackend,
    FirmwareImage,
    InvalidTest,
    ProductFailure,
)
from harness.firmware_workflows import provision_baseline, run_prepared_update
from harness.simulator_adapter import SimulatorDeviceAdapter
from harness.simulator_config import ENABLED_SLOTS
from tests.fixtures.device_snapshots import make_baseline_snapshot, make_boot_snapshot


class BackendContractTests(unittest.TestCase):
    """Exercise the same qualification boundary without connecting to equipment."""

    def setUp(self):
        """Prepare one authorized simulator slot and one isolated physical fixture."""
        slot = ENABLED_SLOTS[0]
        wiring = dict(
            slot=slot, usb_port=slot, pdu_outlet=slot, serial="fixture", hw_rev="A"
        )
        self.simulator = SimulatorDeviceAdapter(wiring, Mock())
        self.inventory = dict(
            inventory_verified=True,
            enabled_device_slots=[slot],
            quarantined_device_slots=[],
            devices={
                str(slot): dict(
                    device_serial_number="fixture",
                    hardware_revision="A",
                    power_outlet=slot,
                    usb_hub_port=slot,
                )
            },
        )
        self.driver = Mock()
        self.physical = create_device(
            slot,
            "interrupt",
            backend="physical",
            inventory=self.inventory,
            controller=self.driver,
        )
        self.baseline = make_baseline_snapshot()
        self.image = FirmwareImage(CANDIDATE_FW, b"test", "digest")
        self.backends = (self.simulator, self.physical)

    def test_common_control_and_rollback(self):
        """Require the same successful update, cold boot and rollback on each adapter."""
        for device in self.backends:
            with self.subTest(backend=type(device).__name__):
                device.start_firmware_update = Mock(return_value="B")
                device.wait_for_reboot = Mock(
                    side_effect=[make_boot_snapshot("B"), self.baseline]
                )
                device.wait_until_ready = Mock(return_value=make_boot_snapshot("B"))
                device.cycle_power = Mock()
                device.request_rollback = Mock()
                result = run_prepared_update(device, self.baseline, self.image)
                self.assertEqual(result, self.baseline)
                device.request_rollback.assert_called_once()
                device.cycle_power.assert_called_once()

    def test_cold_boot_damage_blocks_rollback(self):
        """Never request rollback after the original bank is damaged on restart."""
        for device in self.backends:
            with self.subTest(backend=type(device).__name__):
                device.start_firmware_update = Mock(return_value="B")
                device.wait_for_reboot = Mock(return_value=make_boot_snapshot("B"))
                device.wait_until_ready = Mock(
                    return_value=make_boot_snapshot("B", "incomplete")
                )
                device.cycle_power = Mock()
                device.request_rollback = Mock()
                with self.assertRaisesRegex(ProductFailure, "Original firmware bank"):
                    run_prepared_update(device, self.baseline, self.image)
                device.request_rollback.assert_not_called()

    def test_invalid_baseline_blocks_update(self):
        """Reject an incomplete baseline before writing to either device."""
        for device in self.backends:
            with self.subTest(backend=type(device).__name__):
                device.start_firmware_update = Mock()
                with self.assertRaises(InvalidTest):
                    run_prepared_update(device, make_boot_snapshot(), self.image)
                device.start_firmware_update.assert_not_called()

    def test_common_operations_accept_contract_arguments(self):
        """Check that each backend supports every operation with the shared call shape."""
        for backend in self.backends:
            self.assertIsInstance(backend, DeviceBackend)
            for interface in DeviceBackend.__mro__:
                for name, method in vars(interface).items():
                    if name.startswith("_") or not callable(method):
                        continue
                    with self.subTest(backend=type(backend).__name__, operation=name):
                        arguments = list(signature(method).parameters)[1:]
                        signature(getattr(backend, name)).bind(*arguments)

    def prepare_lab_driver(self):
        """Return approved image bytes and identity-checked snapshots without hardware."""
        self.driver.verify_connections.return_value = True
        self.driver.image_approved.return_value = True
        self.driver.cycle.return_value = True
        self.driver.flash_usb.return_value = True
        self.baseline["info"].update(serial="fixture", hw_rev="A")
        self.driver.read_ready_snapshot.return_value = self.baseline
        self.physical.check_bench_health()
        data = b"approved"
        return FirmwareImage(CANDIDATE_FW, data, sha256(data).hexdigest())

    def test_provision_control_and_rollback_through_driver(self):
        """Drive real adapter methods with the same workflows as the simulator."""
        image = self.prepare_lab_driver()
        baseline_image = FirmwareImage(
            BASELINE_FW, b"baseline", sha256(b"baseline").hexdigest()
        )
        baseline = provision_baseline(self.physical, baseline_image)
        self.driver.flash_usb.assert_called_once()
        updated = make_boot_snapshot("B")
        updated["info"].update(serial="fixture", hw_rev="A")
        self.driver.read_ready_snapshot.side_effect = [updated, updated, self.baseline]
        self.driver.upload.return_value = "B"
        self.driver.wait_for_disconnect.return_value = True
        self.driver.rollback.return_value = True
        run_prepared_update(self.physical, baseline, image)
        self.driver.rollback.assert_called_once()

    def test_interlock_and_cut_evidence(self):
        """Reject an unarmed outlet and a cut without confirmed restoration."""
        image = self.prepare_lab_driver()
        point = next(iter(INTERRUPTION_POINTS))
        phase, progress = INTERRUPTION_POINTS[point]
        self.driver.restore_armed.return_value = False
        with self.assertRaises(InvalidTest):
            self.physical.interrupt_firmware_update(image, point, "B")
        self.driver.cut_during_upload.assert_not_called()
        self.driver.restore_armed.return_value = True
        evidence = dict(
            bank="B",
            outlet=self.physical.device["power_outlet"],
            state=phase,
            progress=progress,
            off_ms=POWER_CUT_MS,
            power_loss=True,
            restored=False,
        )
        self.driver.cut_during_upload.return_value = evidence
        with self.assertRaises(InvalidTest):
            self.physical.interrupt_firmware_update(image, point, "B")
        evidence["restored"] = True
        run_prepared_update(
            self.physical, self.baseline, image, point=point, log=Mock()
        )

    def test_reject_wrong_identity_and_unapproved_image(self):
        """Never accept another device or write bytes without controller approval."""
        image = self.prepare_lab_driver()
        self.baseline["info"]["serial"] = "wrong"
        with self.assertRaises(InvalidTest):
            self.physical.wait_until_ready()
        with self.assertRaises(InvalidTest):
            self.physical.cycle_power()
        self.driver.cycle.assert_not_called()
        self.physical.check_bench_health()
        self.driver.image_approved.return_value = False
        with self.assertRaises(InvalidTest):
            self.physical.start_firmware_update(image)
        self.driver.upload.assert_not_called()
