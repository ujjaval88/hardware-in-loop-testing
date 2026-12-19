# RC-7 model comparison

Model 3.2 meets 5 of 5 aggregate gates at 90% on 1,421 shots from 91 sessions outside the supplied tuning manifest.

## Paired holdout results

| Metric | Tolerance | 3.1 MAE | 3.2 MAE | 3.1 pass | 3.2 pass | Change (pp) | 95% interval (pp) |
|---|---:|---:|---:|---:|---:|---:|---:|
| ball_speed_mph | 1.0 | 0.396 | 0.354 | 96.62% | 98.03% | +1.41 | +0.43 to +2.33 |
| launch_angle_deg | 1.0 | 0.311 | 0.307 | 98.73% | 99.30% | +0.56 | -0.14 to +1.30 |
| spin_rpm | 250.0 | 101.469 | 92.300 | 95.14% | 96.90% | +1.76 | +0.49 to +3.11 |
| spin_axis_deg | 3.0 | 1.471 | 1.436 | 89.16% | 90.71% | +1.55 | -0.96 to +4.03 |
| carry_yd | 4.0 | 1.184 | 1.170 | 99.01% | 99.30% | +0.28 | -0.37 to +0.97 |

## Validation data quality

Of 2,093 references, 78 were invalid. 37 of 128 sessions overlapped model 3.2 tuning. These included 26 already invalid references and 594 additional shots excluded from both models.

Including tuning sessions would give model 3.2 a spin-axis rate of 93.35% instead of 90.71%. Use only the holdout for release decisions.

## Spin axis by handedness and environment

| Group | Shots | Sessions | 3.1 pass | 3.2 pass | Change (pp) | 95% interval (pp) |
|---|---:|---:|---:|---:|---:|---:|
| R indoor | 609 | 39 | 92.61% | 96.88% | +4.27 | +1.74 to +6.83 |
| R outdoor | 535 | 34 | 84.86% | 85.98% | +1.12 | -2.88 to +5.12 |
| L indoor | 127 | 9 | 93.70% | 92.91% | -0.79 | -8.80 to +7.56 |
| L outdoor | 150 | 9 | 86.67% | 80.67% | -6.00 | -17.20 to +6.45 |

Left-handed outdoor passes changed from 130 to 121. 28 shots lost a pass and 19 gained one. 6 sessions declined and 3 improved. Mean signed error changed from +0.139° to +0.789°.
The interval includes zero. Confirm the direction with additional independent outdoor sessions.

Both outdoor groups fall below the 90% aggregate benchmark for model 3.2, including right-handed shots (85.98%). Investigate outdoor accuracy across both groups. The supplied gate applies to the full holdout.

## Hardware coverage

| Revision | All shots | Eligible shots | Eligible sessions |
|---|---:|---:|---:|
| A | 714 | 416 | 28 |
| B | 1379 | 1005 | 63 |
| C | 0 | 0 | 0 |

Revision C has no independent accuracy evidence. Collect reference shots on representative units across environments and handedness before sign-off.

## Interpretation

MAE is mean absolute prediction error in the units shown by the metric name. Bias is mean signed error (prediction minus reference). Tolerance boundaries are inclusive. Gates apply per metric across the holdout. Subgroups are exploratory.

Intervals estimate changes in percentage points using 5,000 paired session bootstrap samples (seed 42). Each draw resamples whole sessions with replacement and weights shots equally. Intervals are unadjusted for multiple comparisons. Only model 3.2 tuning history was supplied.

See [metrics](metrics.csv), [tuning sensitivity](tuning_sensitivity.csv), [subgroups](hand_environment.csv), [coverage](coverage.csv) and [input audit](audit.json).
