1. RC-7 release — NO-GO. Firmware 2.4.1 — NO-GO. Power loss during installation can leave revisions A, B and C unable to boot.
2. The 1x regression on slots 1, 2 and 4 had 24 passes, 9 failures, 0 invalid and 0 skipped. All six control and final provisioning cases passed.
3. At 57% and 59%, devices repeatedly failed to mount bank B without falling back to A. USB recovery restored service.
4. At 95%, every revision booted incomplete bank B. USB recovery succeeded after all nine failures. All nine verdicts remained failed.
5. Slot 3 remains quarantined for intermittent low current. Its earlier invalid provisioning runs are excluded.
6. Reconsider firmware 2.4.1 after fixes pass the power-cut matrix on A, B and C with verified fallback and no incomplete image boots.
7. Model 3.2 — GO WITH CONDITIONS. All five aggregate pass rates exceeded 90% on 1,421 shots after excluding 78 invalid references and 594 tuning-session shots.
8. Left-handed outdoor spin-axis accuracy fell from 86.67% to 80.67%, risking misleading shot-shape feedback. Only nine sessions were available.
9. Revision C has no reference shots. Limit model 3.2 to evaluation until both proposed conditions below are met.
10. Require fresh independent left-handed outdoor sessions with spin-axis pass rate >=90% and no decline vs 3.1, plus >=90% per metric on independent revision C shots.
