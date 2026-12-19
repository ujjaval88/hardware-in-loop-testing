import json
import socket
import threading
import time
from contextlib import contextmanager
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from configuration import INTERRUPTION_POINTS

from .device_contract import (
    DeviceReadyTimeout,
    InvalidTest,
    ProductFailure,
    require_valid_setup,
)
from .simulator_config import BENCH, ENABLED_SLOTS, SECONDS


def simulator_url(port, path):
    """Build a bench or device URL, adding brackets for IPv6 hosts."""
    host = BENCH["host_address"]
    if ":" in host:
        host = f"[{host}]"
    return f"{BENCH['http_scheme']}://{host}:{port}/{path}"


def download_bench_journal():
    """Return the original journal bytes so signed records stay intact."""
    url = simulator_url(BENCH["bench_api_port"], "bench/journal")
    with urlopen(url, timeout=SECONDS["journal_download_timeout"]) as response:
        return response.read()


def send_request(port, path, log, body=None, expected_status=200):
    """Send an HTTP request and record the response or connection error."""
    is_json = isinstance(body, dict)
    data = json.dumps(body).encode() if is_json else body
    http_request = Request(
        simulator_url(port, path),
        data,
        {"Content-Type": "application/json" if is_json else "application/octet-stream"},
    )
    event = http_request.get_method() + " " + path
    try:
        with urlopen(http_request, timeout=SECONDS["http_request_timeout"]) as response:
            raw = response.read()
            log(event, [response.status, raw.decode()])
            require_valid_setup(response.status == expected_status, event)
            return json.loads(raw) if raw else {}
    except HTTPError as error:
        log(event, [error.code, error.read().decode(errors="replace")])
        raise InvalidTest(str(error)) from error
    except OSError as error:
        log(event, str(error))
        raise


class SimulatorDeviceAdapter:
    """Control one simulated device and its assigned bench equipment."""

    def __init__(self, wiring, log):
        """Bind the device to its bench ports and initialize serial monitoring."""
        slot = wiring["slot"]
        require_valid_setup(
            slot in ENABLED_SLOTS
            and wiring["pdu_outlet"] == wiring["usb_port"] == slot,
            "Disabled or quarantined slot or incorrect wiring",
        )
        self.wiring, self.log = wiring, log
        self.usb_path = f"bench/usb/{wiring['usb_port']}"
        self.outlet_path = f"bench/pdu/{wiring['pdu_outlet']}"
        self.network_path = f"bench/net/{wiring['slot']}"
        self.stop = threading.Event()
        self.serial_disconnected = threading.Event()
        self.console_reply = threading.Event()
        self.monitoring_boot = False
        self.post_cut_log = bytearray()

    def bench_request(self, path, body=None, expected_status=200):
        """Send a command to the shared bench controller."""
        return send_request(
            BENCH["bench_api_port"], path, self.log, body, expected_status
        )

    def device_request(self, path, body=None, expected_status=200):
        """Send a command to this slot's firmware API."""
        return send_request(
            self.wiring["api_port"], "api/v1/" + path, self.log, body, expected_status
        )

    @contextmanager
    def capture_serial_log(self, path):
        """Keep a serial reader running for the duration of one test case."""
        with socket.create_connection(
            (BENCH["host_address"], self.wiring["console_port"]),
            SECONDS["serial_connection_timeout"],
        ) as serial_socket:
            serial_socket.settimeout(SECONDS["serial_read_timeout"])
            self.serial_socket = serial_socket

            reader = threading.Thread(target=self._record_serial_output, args=(path,))
            reader.start()
            try:
                yield
            finally:
                self.stop.set()
                reader.join()
            self.check_serial_connection()

    def _serial_chunks(self):
        """Read console bytes until shutdown, allowing quiet periods between messages."""
        while not self.stop.is_set():
            try:
                chunk = self.serial_socket.recv(4096)
            except socket.timeout:
                continue
            if not chunk:
                raise EOFError("serial disconnected")
            yield chunk

    def _record_serial_output(self, path):
        """Save raw serial evidence and notify the test when a console reply completes."""
        recent_output = b""
        try:
            with path.open("wb") as stream:
                for chunk in self._serial_chunks():
                    stream.write(chunk)
                    stream.flush()
                    if self.monitoring_boot:
                        self.post_cut_log.extend(chunk)

                    # The boot count and prompt can span multiple socket reads.
                    recent_output = (recent_output + chunk)[-512:]
                    _, marker, reply = recent_output.rpartition(b"bootcount=")
                    if marker and b"simlm:~# " in reply:
                        self.console_reply.set()
                        recent_output = b""
                    self.log("serial", chunk.decode(errors="replace"))
        except Exception as error:
            self.serial_disconnected.set()
            self.log("serial error", repr(error))

    def check_serial_connection(self):
        """Invalidate the run if serial capture stopped unexpectedly."""
        require_valid_setup(
            not self.serial_disconnected.is_set(), "Lost serial evidence"
        )

    def verify_power_and_link(self):
        """Verify measured outlet current, network availability and serial capture."""
        state = self.bench_request(self.outlet_path)
        # Off-state noise reached 0.006 A. DFU drew at least 0.29 A in Stage 3.
        require_valid_setup(
            state["state"] == "on"
            and state["current_a"] >= BENCH["minimum_powered_on_current_amps"],
            f"Insufficient outlet current: {state}",
        )
        require_valid_setup(
            self.bench_request(self.network_path)["link"] == "up", "Bench network down"
        )
        self.check_serial_connection()

    def check_bench_health(self):
        """Check the slot wiring, recovery state, network and power before testing."""
        usb_status = self.bench_request(self.usb_path)
        require_valid_setup(
            not usb_status["recovery_strap"] and usb_status["device"] is None,
            "Unexpected recovery mode",
        )
        require_valid_setup(
            (usb_status.get("flash") or {}).get("state") != "running", "USB busy"
        )
        require_valid_setup(
            self.bench_request(self.network_path)["link"] == "up", "Network disabled"
        )
        outlet = self.bench_request(self.outlet_path)
        require_valid_setup(
            outlet["outlet"] == self.wiring["pdu_outlet"], "Wrong outlet"
        )
        if outlet["state"] == "off":
            self.bench_request(self.outlet_path + "/on", b"")
            time.sleep(SECONDS["default_poll_interval"])
        self.verify_power_and_link()

    def cycle_power(self):
        """Turn the device off and back on through its assigned power outlet."""
        self.bench_request(self.outlet_path + "/cycle", b"")
        time.sleep(SECONDS["default_poll_interval"])
        self.verify_power_and_link()

    def check_for_boot_loop(self):
        """Allow fallback attempts before reporting repeated mount panics."""
        if (
            self.monitoring_boot
            and self.post_cut_log.count(
                b"end Kernel panic - not syncing: VFS: Unable to mount root fs on"
            )
            >= BENCH["boot_loop_panic_threshold"]
        ):
            self.monitoring_boot = False
            self.verify_power_and_link()
            raise ProductFailure("Repeated root filesystem panics after interruption")

    def read_ready_snapshot(self):
        """Verify device identity and capture diagnostics once the application is ready."""
        info = self.device_request("info")
        require_valid_setup(
            all(info[field] == self.wiring[field] for field in ("serial", "hw_rev")),
            "Identity mismatch",
        )
        require_valid_setup(info["session_id"] is None, "Active session")
        if info["state"] == "ready":
            require_valid_setup(
                self.device_request("health")["status"] == "ok",
                "Unhealthy application",
            )
            diagnostics = self.device_request("diag")
            self.console_reply.clear()
            self.serial_socket.sendall(b"fw_env\n")
            require_valid_setup(
                self.console_reply.wait(SECONDS["console_response_timeout"]),
                "No serial boot environment response",
            )
            self.check_serial_connection()
            snapshot = dict(info=info, diag=diagnostics)
            self.log("snapshot", snapshot)
            return snapshot
        return None

    def wait_for_usb_download_mode(self):
        """Wait for either documented or observed USB recovery identifier."""
        deadline = time.monotonic() + SECONDS["usb_dfu_detection_timeout"]
        while self.bench_request(self.usb_path)["device"] not in (
            "SIMLM-DFU",
            "SIMLM-DFU (download mode)",
        ):
            require_valid_setup(time.monotonic() < deadline, "DFU enumeration timeout")
            time.sleep(SECONDS["dfu_poll_interval"])

    def flash_usb_image(self, image):
        """Verify a new flash job completes with the expected firmware version."""
        job = self.bench_request(self.usb_path + "/flash", image.data, 202)["flash"]
        require_valid_setup(job["state"] == "running", "No new flash observed")
        deadline = time.monotonic() + SECONDS["usb_flash_timeout"]
        # The hub can report 100 percent while the job is still running.
        while time.monotonic() < deadline:
            job = self.bench_request(self.usb_path)["flash"]
            if job["state"] == "done":
                require_valid_setup(
                    job["version"] == image.version and not job["error"],
                    "Flash mismatch",
                )
                break
            require_valid_setup(job["state"] == "running", f"USB flash stopped: {job}")
            time.sleep(SECONDS["default_poll_interval"])
        else:
            raise InvalidTest("Flash timeout")

    def wait_for_reboot(self, timeout=SECONDS["reboot_timeout"]):
        """Observe a disconnect before accepting the next ready state."""
        return self.wait_until_ready(timeout, expect_reboot=True)

    def _poll_readiness(self, expect_reboot, saw_disconnect):
        """Ignore pre-reboot responses and reject unexpected firmware activity."""
        state = self.device_request("firmware/status")["state"]
        if state != "idle":
            if not expect_reboot:
                raise InvalidTest("Unexpected active update")
            return None
        if expect_reboot and not saw_disconnect:
            return None
        return self.read_ready_snapshot()

    def wait_until_ready(
        self, timeout=SECONDS["device_ready_timeout"], expect_reboot=False
    ):
        """Wait for a healthy device and return its identity and diagnostics."""
        deadline = time.monotonic() + timeout
        saw_disconnect = False
        while time.monotonic() < deadline:
            self.check_serial_connection()
            self.check_for_boot_loop()
            try:
                snapshot = self._poll_readiness(expect_reboot, saw_disconnect)
                if snapshot is not None:
                    return snapshot
            except OSError:
                saw_disconnect = True
            time.sleep(SECONDS["device_ready_poll_interval"])
        self.verify_power_and_link()
        if not saw_disconnect:
            raise InvalidTest("No observed reboot")
        raise DeviceReadyTimeout(
            "REST readiness timeout with power and network enabled"
        )

    def set_recovery_strap(self, enabled):
        """Set and confirm the USB recovery pin for the next boot."""
        self.bench_request(self.usb_path + "/recovery", {"enabled": enabled})
        require_valid_setup(
            self.bench_request(self.usb_path)["recovery_strap"] is enabled,
            "USB strap mismatch",
        )

    def restore_via_usb(self, image):
        """Restore both banks through USB and return the device to normal boot mode."""
        self.verify_power_and_link()
        try:
            self.set_recovery_strap(True)
            self.cycle_power()
            self.wait_for_usb_download_mode()
            self.flash_usb_image(image)
        finally:
            self.set_recovery_strap(False)
        self.cycle_power()
        require_valid_setup(
            self.bench_request(self.usb_path)["device"] is None, "DFU still attached"
        )

    def start_firmware_update(self, image):
        """Start an update and return the selected firmware bank."""
        target = self.device_request("firmware", image.data, 202)
        require_valid_setup(
            target["target_version"] == image.version, "Unexpected upload version"
        )
        return target["target_slot"]

    def request_rollback(self):
        """Ask the device to boot the previous firmware bank."""
        self.device_request("firmware/rollback", b"", 202)

    def interrupt_firmware_update(self, image, point, expected_bank):
        """Resolve the simulator trigger before uploading to the inactive bank."""
        require_valid_setup(point in INTERRUPTION_POINTS, "Unknown simulator trigger")
        phase, progress = INTERRUPTION_POINTS[point]
        if self.start_firmware_update(image) != expected_bank:
            raise ProductFailure("Wrong update target")
        return self.interrupt_update(phase, progress)

    def interrupt_update(self, phase, progress):
        """Cut power at the requested update phase and return the last observed status."""
        deadline = time.monotonic() + SECONDS["update_phase_timeout"]
        while time.monotonic() < deadline:
            status = self.device_request("firmware/status")
            if status["state"] == phase and status["progress"] >= progress:
                require_valid_setup(
                    phase != "writing"
                    or status["progress"]
                    <= progress + BENCH["max_cut_overshoot_percentage_points"],
                    "Missed write window",
                )
                break
            require_valid_setup(status["state"] != "idle", "Missed phase")
            time.sleep(
                SECONDS["fast_update_poll_interval"]
                if status.get("progress", 0)
                >= progress - BENCH["fast_poll_window_percentage_points"]
                else SECONDS["update_poll_interval"]
            )
        else:
            raise InvalidTest("Missed phase")
        self.log("cut", status)
        try:
            off = self.bench_request(self.outlet_path + "/off", b"")
            require_valid_setup(
                off["state"] == "off"
                and off["current_a"] < BENCH["minimum_powered_on_current_amps"],
                "Unconfirmed cut",
            )
            time.sleep(SECONDS["power_cut_duration"])
        finally:
            self.post_cut_log.clear()
            self.monitoring_boot = True
            self.bench_request(self.outlet_path + "/on", b"")
        time.sleep(SECONDS["power_restore_delay"])
        self.verify_power_and_link()
        return status
