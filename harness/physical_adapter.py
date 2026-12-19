"""Example hardware boundary. The caller supplies a trusted, slot-bound lab driver."""

from hashlib import sha256

from configuration import INTERRUPTION_POINTS, POWER_CUT_MS

from .device_contract import require_valid_setup


class PhysicalDeviceAdapter:
    """Translate the shared device operations to a lab driver without opening ports."""

    def __init__(self, slot, inventory, controller):
        """Reject unapproved equipment before contacting the controller."""
        from .backend_factory import select_slots

        select_slots(inventory, [slot])
        require_valid_setup(
            inventory.get("inventory_verified") is True, "Unverified inventory"
        )
        require_valid_setup(controller is not None, "A lab controller is required")
        self.device = inventory["devices"][str(slot)].copy()
        self.controller = controller
        self.ready = False

    def check_bench_health(self):
        """Require an independent identity, wiring and power check before writes."""
        self.ready = False
        self.ready = self.controller.verify_connections(self.device.copy()) is True
        require_valid_setup(self.ready, "Physical bench preflight failed")

    def _authorize(self, image=None):
        """Block unchecked writes and require independently approved image bytes."""
        require_valid_setup(self.ready, "Run bench preflight first")
        if image is not None:
            require_valid_setup(
                image.data
                and sha256(image.data).hexdigest() == image.digest
                and self.controller.image_approved(image.version, image.digest) is True,
                "Unapproved firmware",
            )

    def cycle_power(self):
        """Require the assigned outlet to return to powered operation."""
        self._authorize()
        require_valid_setup(
            self.controller.cycle(self.device["power_outlet"]) is True,
            "Power unconfirmed",
        )

    def wait_until_ready(self):
        """Read a normalized info/diag snapshot from the expected device."""
        self.ready = False
        snapshot = self.controller.read_ready_snapshot()
        info = snapshot["info"]
        require_valid_setup(
            info["serial"] == self.device["device_serial_number"]
            and info["hw_rev"] == self.device["hardware_revision"],
            "Unexpected physical device",
        )
        self.check_bench_health()
        return snapshot

    def restore_via_usb(self, image):
        """Require verified USB flash completion and strap release."""
        self._authorize(image)
        require_valid_setup(
            self.controller.flash_usb(self.device["usb_hub_port"], image) is True,
            "USB restore unconfirmed",
        )

    def start_firmware_update(self, image):
        """Return the selected bank for verification by the shared workflow."""
        self._authorize(image)
        return self.controller.upload(image)

    def request_rollback(self):
        """Request one rollback to the original bank."""
        self._authorize()
        require_valid_setup(self.controller.rollback() is True, "Rollback unconfirmed")

    def wait_for_reboot(self):
        """Reject stale responses until the old application disconnects."""
        require_valid_setup(
            self.controller.wait_for_disconnect() is True, "Reboot unconfirmed"
        )
        return self.wait_until_ready()

    def interrupt_firmware_update(self, image, point, expected_bank):
        """Delegate timed switching to an interlocked controller and check its evidence."""
        self._authorize(image)
        phase, progress = INTERRUPTION_POINTS[point]
        outlet = self.device["power_outlet"]
        require_valid_setup(
            self.controller.restore_armed(outlet) is True,
            "Restore interlock unavailable",
        )
        # The driver must check the bank before cutting and restore power autonomously.
        cut = self.controller.cut_during_upload(
            image, expected_bank, outlet, phase, progress, POWER_CUT_MS
        )
        require_valid_setup(
            cut["bank"] == expected_bank
            and cut["outlet"] == outlet
            and cut["state"] == phase
            and cut["progress"] == progress
            and cut["power_loss"] is True
            and cut["restored"] is True
            and cut["off_ms"] == POWER_CUT_MS,
            "Unconfirmed power interruption",
        )
        return cut
