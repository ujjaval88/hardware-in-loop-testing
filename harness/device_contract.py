"""Contract for simulator and physical adapters."""

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Protocol, runtime_checkable


class InvalidTest(Exception):
    """Setup or observation did not support a verdict."""


class ProductFailure(Exception):
    """Observed product behavior violated a test expectation."""


class DeviceReadyTimeout(InvalidTest):
    """The device did not become ready before the deadline."""

    pass


def require_valid_setup(condition, reason):
    """Mark a test invalid when a prerequisite or observation is missing."""
    if not condition:
        raise InvalidTest(reason)


@dataclass(frozen=True)
class FirmwareImage:
    """Store firmware bytes with their version and checksum."""

    version: str
    data: bytes
    digest: str

    @classmethod
    def load_verified(cls, root: Path, version):
        """Read the firmware image and verify its SHA-256 before use."""
        path = root / f"simlm-{version}.img"
        data = path.read_bytes()
        digest = sha256(data).hexdigest()
        require_valid_setup(
            data
            and path.with_suffix(".img.sha256").read_text().split()[:1] == [digest],
            f"Image checksum mismatch: {version}",
        )
        return cls(version, data, digest)


@runtime_checkable
class RecoveryBackend(Protocol):
    """Provide one preselected device with normalized info and diag snapshots."""

    def check_bench_health(self) -> None:
        """Reject unsafe equipment before any firmware write."""
        ...

    def cycle_power(self) -> None:
        """Cycle the assigned outlet and confirm power returns."""
        ...

    def wait_until_ready(self) -> dict:
        """Return a verified snapshot or raise InvalidTest on missing evidence."""
        ...

    def restore_via_usb(self, image: FirmwareImage) -> None:
        """Restore both banks and release recovery mode."""
        ...


@runtime_checkable
class UpdateBackend(RecoveryBackend, Protocol):
    """Add controlled update and rollback operations to a prepared device."""

    def start_firmware_update(self, image: FirmwareImage) -> str:
        """Upload once and return the accepted target bank."""
        ...

    def request_rollback(self) -> None:
        """Request the previously verified firmware bank."""
        ...

    def wait_for_reboot(self) -> dict:
        """Observe a disconnect before accepting the next ready snapshot."""
        ...


@runtime_checkable
class DeviceBackend(UpdateBackend, Protocol):
    """Full qualification contract for one authorized slot."""

    def interrupt_firmware_update(
        self, image: FirmwareImage, point: str, expected_bank: str
    ) -> dict:
        """Perform one update and confirmed power cut, returning state and progress.

        Resolve the named trigger locally. Reject a wrong target before cutting.
        Missing evidence or unsafe equipment raises InvalidTest. A confirmed
        firmware defect raises ProductFailure. Never retry an uncertain write.
        """
        ...
