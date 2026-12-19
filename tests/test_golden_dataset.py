import unittest
from decimal import Decimal

from configuration import BASELINE_MODEL, CANDIDATE_MODEL
from golden.analyze import (
    SPIN_AXIS_METRIC,
    calculate_prediction_error,
    classify_reference_shots,
    estimate_paired_pass_rate_change,
    index_rows_by_id,
    summarize_metric_errors,
)


class GoldenDatasetScoringTests(unittest.TestCase):
    """Verify holdout selection, tolerance boundaries and paired model statistics."""

    def test_inclusive_decimal_boundary(self):
        """Accept both tolerance boundaries and reject a value just outside."""
        tolerance = Decimal("3")
        for predicted, expected_pass in [
            ("4.4", True),
            ("-1.6", True),
            ("4.4001", False),
        ]:
            with self.subTest(predicted=predicted):
                _, passed = calculate_prediction_error(predicted, "1.4", tolerance)
                self.assertEqual(passed, expected_pass)

    def test_reject_nonfinite_measurement(self):
        """Reject non-finite measurements before scoring."""
        with self.assertRaises(ValueError):
            calculate_prediction_error("NaN", "0", 1)

    def test_reject_duplicate_shot_id(self):
        """Prevent duplicate IDs from overwriting earlier shots."""
        with self.assertRaises(ValueError):
            index_rows_by_id([{"id": "a"}, {"id": "a"}], "id")

    def test_session_overlap_invalid_counted_once(self):
        """Count each shot once even when it is invalid and overlaps tuning."""
        metadata = dict(site="lab", captured_on="day", hw_rev="A")
        rows = [
            dict(metadata, session_id=session_id, ref_quality=quality)
            for session_id, quality in [
                ("t", "ok"),
                ("t", "ok"),
                ("t", "bad"),
                ("c", "bad"),
                ("c", "ok"),
            ]
        ]
        groups, counts = classify_reference_shots(rows, {"t": metadata})
        self.assertEqual(groups["clean"], rows[-1:])
        self.assertEqual(len(groups["overlap"]), 2)
        self.assertEqual(counts["invalid", "overlap"], 1)
        self.assertEqual(sum(counts.values()), 5)

    def test_paired_comparison_preserves_sessions(self):
        """Distinguish shot-level gains and losses from session-level changes."""
        rows = [
            {
                "session_id": session_id,
                (BASELINE_MODEL, SPIN_AXIS_METRIC): (0, baseline_passed),
                (CANDIDATE_MODEL, SPIN_AXIS_METRIC): (0, candidate_passed),
            }
            for session_id, baseline_passed, candidate_passed in [
                ("a", True, False),
                ("a", True, False),
                ("b", False, True),
            ]
        ]
        result = estimate_paired_pass_rate_change(rows, SPIN_AXIS_METRIC, 100)
        self.assertEqual(
            (
                result["sessions"],
                result["sessions_worse"],
                result["lost"],
                result["gained"],
            ),
            (2, 1, 2, 1),
        )

    def test_bias_and_absolute_error(self):
        """Keep signed bias separate from absolute error."""
        stats = summarize_metric_errors([(-1, True), (3, False)])
        self.assertEqual((stats["bias"], stats["mae"], stats["rate_pct"]), (1, 2, 50))
