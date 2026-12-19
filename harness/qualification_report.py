"""Provide the same case register and verdict summary for both bench types."""

import csv
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from .device_contract import InvalidTest

FIELDS = ("slot", "workflow", "point", "status", "reason", "evidence")
STATUSES = ("passed", "failed", "invalid", "skipped")


def build_case_record(slot, workflow, point, result, evidence=""):
    """Normalize one attempted or skipped operation for the case register."""
    status = result["status"]
    if status not in STATUSES:
        status = "invalid"
    return dict(
        slot=int(slot),
        workflow=workflow,
        point=point or "",
        status=status,
        reason=result.get("reason", ""),
        evidence=str(evidence),
    )


def write_report(directory, backend, workflow, status, rows, *, reason="", source=None):
    """Write portable evidence links, verdict counts and a flat case table."""
    counts = Counter(row["status"] for row in rows)
    if status == "passed" and (not rows or counts["passed"] != len(rows)):
        raise InvalidTest("Incomplete passing report")
    for row in rows:
        if row["status"] != "passed":
            continue
        path = directory / row["evidence"]
        if not path.is_file() or not path.stat().st_size:
            raise InvalidTest("Missing passing case evidence")
    report = dict(
        schema_version=1,
        backend=backend,
        source=source or backend,
        workflow=workflow,
        recorded_utc=datetime.now(timezone.utc).isoformat(),
        status=status,
        reason=reason,
        counts={key: counts[key] for key in STATUSES},
        cases=rows,
    )
    with (directory / "cases.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    (directory / "report.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )


def collect_simulator_case_records(summary):
    """Flatten single cases and named sweeps without counting parent slots twice."""
    rows = []
    for slot, result in summary["slots"].items():
        base = Path(f"slot-{slot}")
        if "cases" not in result:
            rows.append(
                build_case_record(
                    slot,
                    summary["mode"],
                    None,
                    result,
                    (base / "events.jsonl").as_posix(),
                )
            )
            continue
        for name, case in result["cases"].items():
            is_cut = name not in ("control", "provision")
            path = (
                ""
                if case["status"] == "skipped"
                else (base / name / "events.jsonl").as_posix()
            )
            rows.append(
                build_case_record(
                    slot,
                    "interrupt" if is_cut else name,
                    name if is_cut else None,
                    case,
                    path,
                )
            )
    return rows
