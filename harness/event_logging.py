"""Collect timestamped events without modifying original device evidence."""

import json
import threading
import time


def write_event(stream, timestamp, event, data):
    """Encode one observation using the common timestamp, action and payload layout."""
    stream.write(json.dumps([timestamp, event, data]) + "\n")


def create_event_logger(path):
    """Create a thread-safe event writer for one evidence file."""
    lock = threading.Lock()

    def record_event(event, data):
        """Append one timestamped event as a single JSON line."""
        with lock, path.open("a", encoding="utf8") as stream:
            write_event(stream, time.time(), event, data)

    return record_event
