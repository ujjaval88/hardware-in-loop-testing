import argparse
import csv
import hashlib
import json
import math
import random
from collections import Counter, defaultdict
from decimal import Decimal
from itertools import product
from pathlib import Path
from statistics import mean
from .model_comparison_report import write_model_comparison_report

from configuration import (
    ANALYSIS,
    BASELINE_MODEL,
    CANDIDATE_MODEL,
    SPIN_AXIS_METRIC,
    KIT_DIR,
    RUNS_DIR,
)

MODEL_VERSIONS = (BASELINE_MODEL, CANDIDATE_MODEL)
MEASUREMENT_METRICS = tuple(ANALYSIS["measurement_metrics"])


def validate_condition(condition, message):
    """Stop the analysis with a clear error when a validation check fails."""
    if not condition:
        raise ValueError(message)


def _parse_kit_value(value):
    """Parse a supported configuration list or an exact numeric threshold."""
    if value.startswith("[") and value.endswith("]"):
        return [item.strip().strip("'") for item in value[1:-1].split(",")]
    return Decimal(value)


def read_kit_config(path):
    """Load the numeric settings and supported configuration lists used by the v1 kit."""
    section = ""
    settings = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.partition("#")[0].rstrip()
        if not line:
            continue
        key, separator, value = line.strip().partition(":")
        validate_condition(separator and key, f"Invalid config line {line}")
        if not line.startswith(" "):
            section = ""
        value = value.strip()
        if not value:
            section = key + "."
            continue
        config_key = section + key
        validate_condition(
            config_key not in settings, f"Duplicate config key {config_key}"
        )
        settings[config_key] = _parse_kit_value(value)
    return settings


def read_csv_rows(path):
    """Read CSV rows as dictionaries keyed by column name."""
    with path.open(encoding="utf-8-sig", newline="") as csv_file:
        return list(csv.DictReader(csv_file))


def index_rows_by_id(rows, id_field):
    """Build a lookup by shot or session ID, rejecting missing and duplicate IDs."""
    rows_by_id = {}
    for record in rows:
        row_id = record[id_field]
        validate_condition(
            row_id and row_id.strip() and row_id not in rows_by_id,
            f"Missing or duplicate {id_field}: {row_id}",
        )
        rows_by_id[row_id] = record
    return rows_by_id


def classify_reference_shots(reference_shots, tuning_sessions):
    """Separate valid holdout and tuning shots, counting invalid references only once."""
    shot_groups = defaultdict(list)
    shot_counts = Counter()
    for shot in reference_shots:
        session_id = shot["session_id"]
        reference_quality = shot["ref_quality"]
        validate_condition(
            session_id and reference_quality in ("ok", "bad"),
            "Unknown reference quality or session",
        )

        session_group = "clean"
        if session_id in tuning_sessions:
            session_group = "overlap"
            for field in ("captured_on", "site", "hw_rev"):
                validate_condition(
                    shot[field] == tuning_sessions[session_id][field],
                    f"Conflicting session metadata: {session_id}",
                )

        if reference_quality == "bad":
            shot_counts["invalid", session_group] += 1
            continue

        shot_counts["valid", session_group] += 1
        shot_groups["all_valid"].append(shot)
        shot_groups[session_group].append(shot)

    validate_condition(shot_groups["clean"], "No usable holdout")
    return shot_groups, shot_counts


def calculate_prediction_error(predicted_value, reference_value, tolerance):
    """Return the signed prediction error and whether it falls within tolerance."""
    # Decimal preserves exact boundary values. An error equal to the limit passes.
    signed_error = Decimal(predicted_value) - Decimal(reference_value)
    validate_condition(signed_error.is_finite(), "Non-finite measurement")
    return float(signed_error), abs(signed_error) <= tolerance


def summarize_metric_errors(errors):
    """Calculate errors in the original measurement units and pass rate in percent."""
    signed_errors = [signed_error for signed_error, _ in errors]
    absolute_errors = sorted(abs(signed_error) for signed_error in signed_errors)
    # Nearest-rank percentiles count from one, while list indices start at zero.
    p95_index = math.ceil(0.95 * len(errors)) - 1
    total_shots = len(errors)
    passed_shots = sum(within_limit for _, within_limit in errors)
    return {
        "n": total_shots,
        "passed": passed_shots,
        "failed": total_shots - passed_shots,
        "rate_pct": 100 * passed_shots / total_shots,
        "bias": mean(signed_errors),
        "mae": mean(absolute_errors),
        "rmse": math.sqrt(mean(signed_error**2 for signed_error in signed_errors)),
        "p95_abs": absolute_errors[p95_index],
    }


def _estimate_session_bootstrap_interval(session_totals, bootstrap_draws):
    """Resample whole sessions to estimate the 95% interval in percentage points."""
    random_generator = random.Random(ANALYSIS["bootstrap_random_seed"])
    bootstrap_changes_pp = []
    for _ in range(bootstrap_draws):
        sampled_sessions = random_generator.choices(
            session_totals, k=len(session_totals)
        )
        net_changes, shot_counts = zip(*sampled_sessions)
        bootstrap_changes_pp.append(100 * sum(net_changes) / sum(shot_counts))
    bootstrap_changes_pp.sort()

    return (
        bootstrap_changes_pp[int(0.025 * bootstrap_draws)],
        bootstrap_changes_pp[math.ceil(0.975 * bootstrap_draws) - 1],
    )


def estimate_paired_pass_rate_change(
    shots, metric, bootstrap_draws=ANALYSIS["bootstrap_sample_count"]
):
    """Estimate the change in pass rate by resampling whole sessions."""
    session_pass_changes = defaultdict(list)
    for shot in shots:
        _, baseline_passed = shot[BASELINE_MODEL, metric]
        _, candidate_passed = shot[CANDIDATE_MODEL, metric]
        # A newly passing shot adds one. A lost pass subtracts one.
        session_pass_changes[shot["session_id"]].append(
            int(candidate_passed) - int(baseline_passed)
        )

    # Shots in one session can be correlated. Draw sessions together, keeping
    # each session's net change and shot count so every shot has equal weight.
    session_totals = [
        (sum(pass_changes), len(pass_changes))
        for pass_changes in session_pass_changes.values()
    ]
    low_pp, high_pp = _estimate_session_bootstrap_interval(
        session_totals, bootstrap_draws
    )
    return {
        "sessions": len(session_totals),
        "sessions_worse": sum(
            net_pass_change < 0 for net_pass_change, _ in session_totals
        ),
        "sessions_better": sum(
            net_pass_change > 0 for net_pass_change, _ in session_totals
        ),
        "gained": sum(
            pass_changes.count(1) for pass_changes in session_pass_changes.values()
        ),
        "lost": sum(
            pass_changes.count(-1) for pass_changes in session_pass_changes.values()
        ),
        "low_pp": low_pp,
        "high_pp": high_pp,
    }


def write_results_csv(path, rows):
    """Export results to CSV, rounding floating-point values only for display."""
    with path.open("w", encoding="utf-8", newline="") as output_file:
        csv_writer = csv.DictWriter(output_file, fieldnames=list(rows[0]))
        csv_writer.writeheader()
        for record in rows:
            csv_writer.writerow(
                {
                    column: round(value, 6) if isinstance(value, float) else value
                    for column, value in record.items()
                }
            )


def load_tolerances_and_gate(path):
    """Read the tolerance for each metric and the minimum overall pass rate."""
    settings = read_kit_config(path)
    minimum_pass_rate = settings["release_gate.min_pass_rate"]
    metric_tolerances = {
        metric: settings[f"metrics.{metric}"] for metric in MEASUREMENT_METRICS
    }

    validate_condition(settings["version"] == 1, "Expected version 1 tolerances")
    validate_condition(0 <= minimum_pass_rate <= 1, "Pass rate must be between 0 and 1")
    validate_condition(
        all(limit > 0 for limit in metric_tolerances.values()),
        "Tolerances must be positive",
    )
    return metric_tolerances, minimum_pass_rate


def score_model_predictions(
    version_dir, references_by_id, valid_shots, metric_tolerances
):
    """Attach each model's signed error and pass flag to each valid shot."""
    for model_version in MODEL_VERSIONS:
        predictions_by_id = index_rows_by_id(
            read_csv_rows(version_dir / f"predictions_model_{model_version}.csv"),
            "shot_id",
        )
        # Check the entire export before filtering so missing shots cannot go unnoticed.
        validate_condition(
            references_by_id.keys() == predictions_by_id.keys(),
            f"Unmatched shot IDs for {model_version}",
        )

        for shot in valid_shots:
            prediction = predictions_by_id[shot["shot_id"]]
            for metric, tolerance in metric_tolerances.items():
                shot[model_version, metric] = calculate_prediction_error(
                    prediction[f"pred_{metric}"], shot[f"ref_{metric}"], tolerance
                )


def compare_models_for_metric(
    group_label,
    shots,
    metric,
    tolerance,
    *,
    minimum_pass_rate=None,
    include_confidence_interval=False,
):
    """Build one CSV row comparing both models on the same shots."""
    comparison = dict(group=group_label, metric=metric, tolerance=tolerance)
    for model_version in MODEL_VERSIONS:
        error_summary = summarize_metric_errors(
            [shot[model_version, metric] for shot in shots]
        )
        for statistic, value in error_summary.items():
            comparison[f"{model_version}_{statistic}"] = value

        # Use counts before rounding. Only the full holdout has a release gate.
        if minimum_pass_rate is not None:
            meets_gate = (
                error_summary["passed"] >= minimum_pass_rate * error_summary["n"]
            )
            comparison[f"{model_version}_gate"] = "pass" if meets_gate else "fail"

    comparison["delta_pp"] = (
        comparison[f"{CANDIDATE_MODEL}_rate_pct"]
        - comparison[f"{BASELINE_MODEL}_rate_pct"]
    )
    if include_confidence_interval:
        comparison.update(estimate_paired_pass_rate_change(shots, metric))
    return comparison


def compare_models_across_metrics(
    group_label,
    shots,
    metric_tolerances,
    *,
    minimum_pass_rate=None,
    include_confidence_interval=False,
):
    """Compare both models across all configured metrics for one group of shots."""
    if not shots:
        return []
    return [
        compare_models_for_metric(
            group_label,
            shots,
            metric,
            limit,
            minimum_pass_rate=minimum_pass_rate,
            include_confidence_interval=include_confidence_interval,
        )
        for metric, limit in metric_tolerances.items()
    ]


def group_shots_by_field(shots, field):
    """Group shots by a shared field, such as hardware revision or session ID."""
    shot_groups = defaultdict(list)
    for shot in shots:
        shot_groups[shot[field]].append(shot)
    return shot_groups


def analyze_configuration_coverage(
    reference_shots, holdout_shots, supported_configs, metric_tolerances
):
    """Show coverage gaps even when no shots exist for a supported configuration."""
    config_keys_by_field = {
        "hw_rev": "hardware_revisions",
        "environment": "environments",
        "handedness": "handedness",
        "fw_version": "firmware",
        "club": None,
        "site": None,
        "calibration_id": None,
    }
    coverage_rows = []
    configuration_results = []
    for field, config_key in config_keys_by_field.items():
        raw_shot_counts = Counter(shot[field] for shot in reference_shots)
        eligible_by_value = group_shots_by_field(holdout_shots, field)
        field_values = set(raw_shot_counts)
        if config_key:
            field_values.update(supported_configs[config_key])

        for value in sorted(field_values):
            matching_shots = eligible_by_value[value]
            coverage_rows.append(
                {
                    "field": field,
                    "value": value,
                    "raw": raw_shot_counts[value],
                    "eligible": len(matching_shots),
                    "sessions": len(group_shots_by_field(matching_shots, "session_id")),
                }
            )
            configuration_results.extend(
                compare_models_across_metrics(
                    f"{field}={value}", matching_shots, metric_tolerances
                )
            )
    return coverage_rows, configuration_results


def compare_by_handedness_and_environment(
    holdout_shots, supported_configs, metric_tolerances
):
    """Compare handedness and environment together to uncover hidden regressions."""
    shots_by_segment = defaultdict(list)
    for shot in holdout_shots:
        shots_by_segment[shot["handedness"], shot["environment"]].append(shot)

    segment_results = []
    left_outdoor_sessions = []
    for hand, environment in product(
        supported_configs["handedness"], supported_configs["environments"]
    ):
        shots = shots_by_segment[hand, environment]
        segment_results.extend(
            compare_models_across_metrics(
                f"{hand} {environment}",
                shots,
                metric_tolerances,
                include_confidence_interval=True,
            )
        )

        # Check whether one session explains the left-handed outdoor decline.
        if (hand, environment) == ("L", "outdoor"):
            sessions = group_shots_by_field(shots, "session_id")
            for session_id, session_shots in sorted(sessions.items()):
                left_outdoor_sessions.append(
                    compare_models_for_metric(
                        session_id,
                        session_shots,
                        SPIN_AXIS_METRIC,
                        metric_tolerances[SPIN_AXIS_METRIC],
                    )
                )
    return segment_results, left_outdoor_sessions


def build_dataset_audit(
    dataset_dir,
    reference_shots,
    tuning_sessions,
    holdout_shots,
    shot_counts,
    minimum_pass_rate,
):
    """Record exclusions and input hashes so reviewers can reproduce the analysis."""
    version_dir = dataset_dir / "v1"
    input_paths = [
        dataset_dir / "tolerances.yaml",
        dataset_dir / "supported_configs.yaml",
        version_dir / "golden_v1.csv",
        version_dir / f"tuning_manifest_model_{CANDIDATE_MODEL}.csv",
    ]
    input_paths.extend(
        version_dir / f"predictions_model_{model_version}.csv"
        for model_version in MODEL_VERSIONS
    )
    reference_session_ids = {shot["session_id"] for shot in reference_shots}
    return {
        "total": len(reference_shots),
        "manifest_sessions": len(tuning_sessions),
        "reference_sessions": len(reference_session_ids),
        "overlapping_sessions": len(
            reference_session_ids.intersection(tuning_sessions)
        ),
        "holdout_sessions": len(group_shots_by_field(holdout_shots, "session_id")),
        "counts": {"_".join(key): count for key, count in shot_counts.items()},
        "gate": float(minimum_pass_rate),
        "sha256": {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in input_paths
        },
    }


def analyze_golden_dataset(dataset_dir: Path, output_dir: Path):
    """Compare both models on independent shots and save the evidence."""
    version_dir = dataset_dir / "v1"
    metric_tolerances, minimum_pass_rate = load_tolerances_and_gate(
        dataset_dir / "tolerances.yaml"
    )
    supported_configs = read_kit_config(dataset_dir / "supported_configs.yaml")
    references_by_id = index_rows_by_id(
        read_csv_rows(version_dir / "golden_v1.csv"), "shot_id"
    )
    tuning_sessions = index_rows_by_id(
        read_csv_rows(version_dir / f"tuning_manifest_model_{CANDIDATE_MODEL}.csv"),
        "session_id",
    )

    # Exclude entire tuning sessions from both models for a fair comparison.
    shot_groups, shot_counts = classify_reference_shots(
        references_by_id.values(), tuning_sessions
    )
    holdout_shots = shot_groups["clean"]
    score_model_predictions(
        version_dir, references_by_id, shot_groups["all_valid"], metric_tolerances
    )
    overall_results = compare_models_across_metrics(
        "clean",
        holdout_shots,
        metric_tolerances,
        minimum_pass_rate=minimum_pass_rate,
        include_confidence_interval=True,
    )

    # These extra comparisons show how tuning overlap affects reported accuracy.
    tuning_comparisons = []
    for group in ("all_valid", "overlap"):
        tuning_comparisons.extend(
            compare_models_across_metrics(group, shot_groups[group], metric_tolerances)
        )
    coverage_rows, configuration_results = analyze_configuration_coverage(
        references_by_id.values(), holdout_shots, supported_configs, metric_tolerances
    )
    segment_results, left_outdoor_sessions = compare_by_handedness_and_environment(
        holdout_shots, supported_configs, metric_tolerances
    )
    dataset_audit = build_dataset_audit(
        dataset_dir,
        references_by_id.values(),
        tuning_sessions,
        holdout_shots,
        shot_counts,
        minimum_pass_rate,
    )

    output_dir.mkdir(exist_ok=True, parents=True)
    csv_tables = {
        "metrics.csv": overall_results,
        "tuning_sensitivity.csv": tuning_comparisons,
        "coverage.csv": coverage_rows,
        "breakdown.csv": configuration_results,
        "hand_environment.csv": segment_results,
        "left_outdoor_sessions.csv": left_outdoor_sessions,
    }
    for filename, rows in csv_tables.items():
        if rows:
            write_results_csv(output_dir / filename, rows)
    (output_dir / "audit.json").write_text(
        json.dumps(dataset_audit, indent=2), encoding="utf-8"
    )
    write_model_comparison_report(
        output_dir,
        dataset_audit,
        overall_results,
        segment_results,
        tuning_comparisons,
        coverage_rows,
    )
    return (
        dataset_audit,
        overall_results,
        segment_results,
        tuning_comparisons,
        coverage_rows,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    default_dataset_dir = KIT_DIR / "golden"
    parser.add_argument("--data", type=Path, default=default_dataset_dir)
    parser.add_argument("--out", type=Path, default=RUNS_DIR / "golden")
    args = parser.parse_args()

    dataset_audit, overall_results, segment_results, _, _ = analyze_golden_dataset(
        args.data, args.out
    )
    print(dataset_audit["counts"])
    spin_axis_results = [
        metric_result
        for metric_result in segment_results
        if metric_result["metric"] == SPIN_AXIS_METRIC
    ]
    for metric_result in overall_results + spin_axis_results:
        print(
            metric_result["group"],
            metric_result["metric"],
            round(metric_result[f"{BASELINE_MODEL}_rate_pct"], 3),
            round(metric_result[f"{CANDIDATE_MODEL}_rate_pct"], 3),
            round(metric_result["low_pp"], 2),
            round(metric_result["high_pp"], 2),
        )
