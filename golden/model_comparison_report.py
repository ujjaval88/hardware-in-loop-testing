"""Build the Golden Dataset Markdown report from unrounded analysis results."""

from configuration import ANALYSIS, BASELINE_MODEL, CANDIDATE_MODEL, SPIN_AXIS_METRIC


def format_pass_rate_comparison(metric_result):
    """Format the pass rates, change and confidence interval shared by both tables."""
    return (
        f"{metric_result[f'{BASELINE_MODEL}_rate_pct']:.2f}% | {metric_result[f'{CANDIDATE_MODEL}_rate_pct']:.2f}% | "
        f"{metric_result['delta_pp']:+.2f} | {metric_result['low_pp']:+.2f} to {metric_result['high_pp']:+.2f}"
    )


def build_holdout_results_section(dataset_audit, overall_results):
    """Summarize release gate compliance and compare accuracy on independent shots."""
    gate_percent = dataset_audit["gate"] * 100
    shot_count = dataset_audit["counts"]["valid_clean"]
    metrics_passed = sum(
        metric_result[f"{CANDIDATE_MODEL}_gate"] == "pass"
        for metric_result in overall_results
    )

    section_lines = [
        "# RC-7 model comparison",
        "",
        f"Model {CANDIDATE_MODEL} meets {metrics_passed} of {len(overall_results)} aggregate gates at {gate_percent:g}% "
        f"on {shot_count:,} shots from {dataset_audit['holdout_sessions']} sessions outside the supplied tuning manifest.",
        "",
        "## Paired holdout results",
        "",
        f"| Metric | Tolerance | {BASELINE_MODEL} MAE | {CANDIDATE_MODEL} MAE | {BASELINE_MODEL} pass | {CANDIDATE_MODEL} pass | Change (pp) | 95% interval (pp) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for metric_result in overall_results:
        section_lines.append(
            f"| {metric_result['metric']} | {metric_result['tolerance']} | "
            f"{metric_result[f'{BASELINE_MODEL}_mae']:.3f} | {metric_result[f'{CANDIDATE_MODEL}_mae']:.3f} | {format_pass_rate_comparison(metric_result)} |"
        )
    return section_lines


def build_data_quality_section(dataset_audit, overall_results, tuning_comparisons):
    """Explain the exclusions and show how tuning overlap affects spin-axis accuracy."""
    shot_counts = dataset_audit["counts"]
    # Some invalid references also belong to tuning sessions. Count them only once.
    invalid_tuning_shots = shot_counts.get("invalid_overlap", 0)
    invalid_references = shot_counts.get("invalid_clean", 0) + invalid_tuning_shots
    valid_tuning_shots = shot_counts.get("valid_overlap", 0)

    section_lines = [
        "## Validation data quality",
        "",
        f"Of {dataset_audit['total']:,} references, {invalid_references} were invalid. "
        f"{dataset_audit['overlapping_sessions']} of {dataset_audit['reference_sessions']} sessions overlapped model {CANDIDATE_MODEL} tuning. "
        f"These included {invalid_tuning_shots} already invalid references and "
        f"{valid_tuning_shots} additional shots excluded from both models.",
    ]

    # The all_valid group includes the tuning sessions excluded from the holdout.
    holdout_spin_axis = next(
        metric_result
        for metric_result in overall_results
        if metric_result["metric"] == SPIN_AXIS_METRIC
    )
    for metric_result in tuning_comparisons:
        if (
            metric_result["metric"] == SPIN_AXIS_METRIC
            and metric_result["group"] == "all_valid"
        ):
            section_lines.append("")
            section_lines.append(
                f"Including tuning sessions would give model {CANDIDATE_MODEL} a spin-axis rate of "
                f"{metric_result[f'{CANDIDATE_MODEL}_rate_pct']:.2f}% instead of {holdout_spin_axis[f'{CANDIDATE_MODEL}_rate_pct']:.2f}%. "
                "Use only the holdout for release decisions."
            )
    return section_lines


def summarize_left_handed_outdoor_results(segment):
    """Describe changes for left-handed outdoor shots and flag an uncertain trend."""
    section_lines = [
        f"Left-handed outdoor passes changed from {segment[f'{BASELINE_MODEL}_passed']} to {segment[f'{CANDIDATE_MODEL}_passed']}. "
        f"{segment['lost']} shots lost a pass and {segment['gained']} gained one. "
        f"{segment['sessions_worse']} sessions declined and {segment['sessions_better']} improved. "
        f"Mean signed error changed from {segment[f'{BASELINE_MODEL}_bias']:+.3f}° to {segment[f'{CANDIDATE_MODEL}_bias']:+.3f}°."
    ]
    if segment["low_pp"] <= 0 <= segment["high_pp"]:
        section_lines.append(
            "The interval includes zero. Confirm the direction with additional independent outdoor sessions."
        )
    return section_lines


def build_spin_axis_section(segment_results, gate):
    """Compare spin-axis performance across handedness and playing environments."""
    section_lines = [
        "## Spin axis by handedness and environment",
        "",
        f"| Group | Shots | Sessions | {BASELINE_MODEL} pass | {CANDIDATE_MODEL} pass | Change (pp) | 95% interval (pp) |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    left_outdoor_notes = []
    outdoor_rates = {}
    for segment in segment_results:
        if segment["metric"] != SPIN_AXIS_METRIC:
            continue
        section_lines.append(
            f"| {segment['group']} | {segment[f'{BASELINE_MODEL}_n']} | {segment['sessions']} | {format_pass_rate_comparison(segment)} |"
        )
        if segment["group"] in ("L outdoor", "R outdoor"):
            outdoor_rates[segment["group"]] = segment[f"{CANDIDATE_MODEL}_rate_pct"]
        if segment["group"] == "L outdoor":
            left_outdoor_notes = summarize_left_handed_outdoor_results(segment)

    # Keep the commentary below the complete Markdown table.
    if left_outdoor_notes:
        section_lines.append("")
        section_lines.extend(left_outdoor_notes)
    if len(outdoor_rates) == 2 and max(outdoor_rates.values()) < 100 * gate:
        section_lines.extend(
            [
                "",
                f"Both outdoor groups fall below the {gate:.0%} aggregate benchmark for model {CANDIDATE_MODEL}, "
                f"including right-handed shots ({outdoor_rates['R outdoor']:.2f}%). "
                "Investigate outdoor accuracy across both groups. The supplied gate applies to the full holdout.",
            ]
        )
    return section_lines


def build_hardware_coverage_section(coverage_rows):
    """List shot and session counts by revision and flag gaps in validation coverage."""
    section_lines = [
        "## Hardware coverage",
        "",
        "| Revision | All shots | Eligible shots | Eligible sessions |",
        "|---|---:|---:|---:|",
    ]
    uncovered_revisions = []
    for hardware in coverage_rows:
        if hardware["field"] != "hw_rev":
            continue
        revision = hardware["value"]
        section_lines.append(
            f"| {revision} | {hardware['raw']} | {hardware['eligible']} | {hardware['sessions']} |"
        )
        if hardware["eligible"] == 0:
            uncovered_revisions.append(revision)

    for revision in uncovered_revisions:
        section_lines.append("")
        section_lines.append(
            f"Revision {revision} has no independent accuracy evidence. "
            "Collect reference shots on representative units across environments and handedness before sign-off."
        )
    return section_lines


def build_interpretation_section():
    """Explain how to read the metrics and intervals and link to supporting evidence."""
    return [
        "## Interpretation",
        "",
        "MAE is mean absolute prediction error in the units shown by the metric name. "
        "Bias is mean signed error (prediction minus reference). Tolerance boundaries are inclusive. "
        "Gates apply per metric across the holdout. Subgroups are exploratory.",
        "",
        f"Intervals estimate changes in percentage points using {ANALYSIS['bootstrap_sample_count']:,} paired session bootstrap samples "
        f"(seed {ANALYSIS['bootstrap_random_seed']}). Each draw resamples whole sessions with replacement and weights shots equally. "
        f"Intervals are unadjusted for multiple comparisons. Only model {CANDIDATE_MODEL} tuning history was supplied.",
        "",
        "See [metrics](metrics.csv), [tuning sensitivity](tuning_sensitivity.csv), "
        "[subgroups](hand_environment.csv), [coverage](coverage.csv) and [input audit](audit.json).",
    ]


def write_model_comparison_report(
    output_dir,
    dataset_audit,
    overall_results,
    segment_results,
    tuning_comparisons,
    coverage_rows,
):
    """Assemble the report sections in reading order and save them to REPORT.md."""
    sections = [
        build_holdout_results_section(dataset_audit, overall_results),
        build_data_quality_section(dataset_audit, overall_results, tuning_comparisons),
        build_spin_axis_section(segment_results, dataset_audit["gate"]),
        build_hardware_coverage_section(coverage_rows),
        build_interpretation_section(),
    ]
    paragraphs = ["\n".join(section) for section in sections]
    markdown_report = "\n\n".join(paragraphs) + "\n"
    (output_dir / "REPORT.md").write_text(markdown_report, encoding="utf-8")
