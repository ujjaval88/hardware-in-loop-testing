"""Load simulator wiring and triggers only for simulator operations."""

import json
import math
import re
from ipaddress import IPv6Address

from configuration import (
    SECONDS as SHARED_SECONDS,
)
from configuration import (
    SETTINGS,
    bench_configuration_path,
    validate_slot_selection,
    validate_timing,
)


def validate_simulator_connection(bench):
    """Check that the HTTP scheme and host can be used to build simulator URLs."""
    if bench.get("http_scheme") not in ("http", "https"):
        raise ValueError("http_scheme must be http or https")
    host_address = bench.get("host_address")
    if not isinstance(host_address, str) or not host_address:
        raise ValueError("A simulator host_address is required")
    if ":" in host_address:
        IPv6Address(host_address)  # Use an unbracketed address for the serial socket.
    elif not all(
        re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label)
        for label in host_address.split(".")
    ):
        raise ValueError("Use a hostname or IP address without a scheme, port or path")


def validate_bench_settings(bench):
    """Prevent unsafe slot selections and reject invalid simulator limits."""
    validate_simulator_connection(bench)
    validate_slot_selection(bench)
    if bench["simulator_time_scale"] not in (1, 5):
        raise ValueError("Expected simulator speed 1 or 5")
    for setting_name in (
        "bench_api_port",
        "serial_console_port_base",
        "device_api_port_base",
        "boot_loop_panic_threshold",
        "max_bench_discovery_attempts",
    ):
        if type(bench[setting_name]) is not int or bench[setting_name] <= 0:
            raise ValueError(f"Expected a positive integer for {setting_name}")
    if not 0 < bench["minimum_powered_on_current_amps"] < math.inf:
        raise ValueError("Invalid power threshold")


def load_simulator_bench(settings):
    """Read and validate the simulator file before starting Docker or opening sockets."""
    path = bench_configuration_path(settings, "simulator")
    bench = json.loads(path.read_text(encoding="utf-8-sig"))
    validate_bench_settings(bench)
    if "firmware_power_cut_points" in bench:
        raise ValueError("Configure power-cut points only in qualification.json")
    timers = bench["timing_seconds"]
    validate_timing(timers)
    if timers.keys() & SHARED_SECONDS.keys():
        raise ValueError("Simulator timing must not override shared timeouts")
    return bench


BENCH = load_simulator_bench(SETTINGS)
ENABLED_SLOTS = tuple(BENCH["enabled_device_slots"])
SECONDS = {**SHARED_SECONDS, **BENCH["timing_seconds"]}
