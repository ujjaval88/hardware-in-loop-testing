"""Verify portable reports and timestamped evidence without a live bench."""

import csv
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from harness.device_contract import InvalidTest
from harness.event_logging import create_event_logger
from harness.qualification_report import (
    build_case_record,
    collect_simulator_case_records,
    write_report,
)


class QualificationEvidenceTests(unittest.TestCase):
    """Enforce the same evidence and reporting rules on both backends."""

    def setUp(self):
        """Keep generated evidence outside the saved qualification runs."""
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_event_order(self):
        """Preserve the order of requested and confirmed actions before the verdict."""
        path = self.root / "events.jsonl"
        log = create_event_logger(path)
        log("flash", "requested")
        log("flash", "confirmed")
        log("result", "passed")
        events = [json.loads(line) for line in path.read_text().splitlines()]
        self.assertEqual(
            [data for _, _, data in events], ["requested", "confirmed", "passed"]
        )
        self.assertTrue(all(isinstance(timestamp, float) for timestamp, _, _ in events))

    def test_missing_evidence_blocks_pass(self):
        """Reject an empty result set, missing evidence and zero-byte case logs."""
        row = build_case_record(
            1, "control", None, {"status": "passed"}, "events.jsonl"
        )
        for condition in ("empty", "missing", "zero-byte"):
            rows = [] if condition == "empty" else [row]
            if condition == "zero-byte":
                (self.root / "events.jsonl").touch()
            with self.subTest(condition=condition), self.assertRaises(InvalidTest):
                write_report(self.root, "physical", "control", "passed", rows)

    def test_simulator_case_register(self):
        """Count individual outcomes and preserve relative links and failure reasons."""
        cases = {
            "early": {"status": "passed"},
            "partition": {"status": "failed", "reason": "panic, no fallback"},
            "post": {"status": "invalid"},
            "late": {"status": "skipped"},
        }
        rows = collect_simulator_case_records(
            {"mode": "interrupt", "slots": {1: {"cases": cases, "status": "failed"}}}
        )
        for row in rows:
            if row["evidence"]:
                path = self.root / row["evidence"]
                path.parent.mkdir(parents=True)
                create_event_logger(path)("result", cases[row["point"]])
        write_report(self.root, "simulator", "interrupt", "failed", rows)
        report = json.loads((self.root / "report.json").read_bytes())
        self.assertEqual(
            report["counts"], dict(passed=1, failed=1, invalid=1, skipped=1)
        )
        with (self.root / "cases.csv").open(newline="") as stream:
            register = list(csv.DictReader(stream))
        self.assertEqual(register[1]["reason"], "panic, no fallback")
        self.assertEqual(register[-1]["evidence"], "")
        self.assertEqual(register[0]["evidence"], "slot-1/early/events.jsonl")

    def test_skipped_hardware_is_not_a_pass(self):
        """Keep blocked slots visible without inventing an evidence link."""
        rows = [
            build_case_record(
                4, "interrupt", "late", {"status": "skipped", "reason": "Interlock"}
            )
        ]
        self.assertEqual(rows[0]["reason"], "Interlock")
        self.assertEqual(rows[0]["evidence"], "")
        with self.assertRaises(InvalidTest):
            write_report(self.root, "physical", "regression", "passed", rows)

    def test_write_one_json_record_per_event(self):
        """Verify that each logged event can be parsed independently."""
        with TemporaryDirectory() as folder:
            path = Path(folder) / "events.jsonl"
            log = create_event_logger(path)
            for event_number in range(2):
                log("step", event_number)
            self.assertEqual(
                [json.loads(line)[2] for line in path.read_text().splitlines()], [0, 1]
            )
