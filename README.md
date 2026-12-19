# RC-7 qualification for the Sim-LM golf launch monitor

**Release decision: NO-GO.** Firmware 2.4.1 can leave the device in a boot loop or boot a bank marked incomplete. Model 3.2 met all five aggregate accuracy gates, but approval is limited to evaluation pending additional outdoor and revision C testing.

[Release decision and conditions](SIGNOFF.md) · [Defects and reproduction steps](BUGS.md) · [Model memo](runs/golden/MEMO.md) · [Evidence index](runs/README.md)

## Run the full qualification

Use Python 3.10+ and Docker Engine with Compose v2. On Windows, install Python on Windows and in Ubuntu under WSL2, with Docker available inside Ubuntu. The Python code uses only the standard library. Substitute `python3` where needed.

Extract the ZIP beside the supplied kit. Run commands from the directory containing [run_all.py](run_all.py).

```text
workspace/
├── RC7-Device-Quality/
│   ├── run_all.py
│   └── config/
└── rc7-kit/
    ├── firmware/
    ├── golden/
    ├── image/
    └── compose.yml
```

```bash
python run_all.py --qualify regression
```

The launcher runs the offline tests and Golden Dataset analysis, starts the simulator, then runs a control, nine power cuts and final provisioning on each enabled slot. Allow about 30 minutes at normal speed (1×). **Live runs change simulated firmware and power state.** Use `python run_all.py --offline` to run the tests and analysis without starting Docker.

**Expected result for the supplied RC-7 build:** exit code **1** when the nine documented firmware failures reproduce. The [submitted run](runs/20261218T112426002469Z/report.json) completed all 33 cases with 24 passes, nine failures, zero invalid and zero skipped.

### Configure a different kit location

Point to the directory containing `compose.yml`. The [configuration loader](configuration.py) uses the following precedence.

| Priority | Method | Example |
|---|---|---|
| 1 | Path for one run | `python run_all.py "D:\Projects\rc7-kit" --qualify regression` |
| 2 | Environment variable | PowerShell `$env:RC7_KIT = "D:\Projects\rc7-kit"` or Bash `export RC7_KIT="/path/to/rc7-kit"` |
| 3 | Persistent setting | Set `"kit_directory": "D:/Projects/rc7-kit"` in [qualification.json](config/qualification.json) |

The ZIP default `../rc7-kit` resolves from the directory containing `run_all.py`. Clear a shell override with `Remove-Item Env:RC7_KIT` in PowerShell or `unset RC7_KIT` in Bash.

### Bench configuration

[qualification.json](config/qualification.json) selects the simulator by default and defines the firmware and model versions, timeouts, interruption points and analysis settings. [simulator_bench.json](config/simulator_bench.json) sets the host, ports, speed and slot policy. The [Docker launcher](start-bench.sh) binds published ports to local IPv4 loopback.

Slots **1, 2 and 4** run in parallel. **Slot 3 is quarantined** after two restores showed intermittent low current and no confirmed boot. Keep it excluded until power delivery is verified and the slot is requalified. The [earlier four-slot control and fault evidence](runs/README.md) explain the exclusion.

## Part A — Firmware qualification

The [runner](harness/runner.py) orders cases within a slot. The [shared workflows](harness/firmware_workflows.py) call operations defined by the [device contract](harness/device_contract.py). The [factory](harness/backend_factory.py) selects the adapter. The [simulator adapter](harness/simulator_adapter.py) handles REST requests and serial communication.

1. **Preflight and provisioning.** Check wiring, USB state, network and power. Verify the input image SHA-256, enter USB recovery, flash 2.3.9 and release the recovery strap. Verify both banks and model 3.1 across two boots.
2. **Control.** Install 2.4.1 on the inactive bank. Check model 3.2, cold-boot persistence and the original bank before requesting rollback.
3. **Interruption sweep.** Restore the baseline before each update, interrupt power for a target of 0.5 seconds and verify the selected bank on two boots. An interrupted write must never activate the target. During verification or reboot, either valid bank may survive.
4. **Final provisioning.** Restore both banks to valid 2.3.9. All three active devices completed this step.

| Update phase | Named triggers and requested progress | Submitted result |
|---|---|---|
| Writing | `early` 10%, `prior` 47%, `layout` 52%, `mid` 55% | 12 passed |
| Writing | `partition` 57%, `post` 59% | 6 boot loops, FW-01 |
| Writing | `late` 95% | 3 incomplete-bank boots, FW-02 |
| Verifying and rebooting | `verify` 100%, `reboot` 100% | 6 passed |

The trigger is a requested window. Check the recorded `cut` event for actual progress. For example, compare the [57% events](runs/20261218T112426002469Z/slot-1/partition/events.jsonl) with the [serial log](runs/20261218T112426002469Z/slot-1/partition/serial.log).

### Focused runs

| Purpose | Command |
|---|---|
| Check enabled slots | `python run_all.py --health` |
| Restore Slot 1 | `python run_all.py --provision 1` |
| Update and roll back Slot 1 | `python run_all.py --control 1` |
| Reproduce a single cut | `python run_all.py --interrupt 1 --point partition` |
| Run only the nine-point sweep after offline checks | `python run_all.py` |
| Restore every enabled slot | `python run_all.py --qualify provision` |

### Connecting real equipment later

The [physical adapter](harness/physical_adapter.py) accepts a verified [device inventory](config/physical_bench.json) and a controller bound to one slot. A lab driver must verify identity, wiring, image approval and power restoration, and perform the timed cuts. The [contract tests](tests/integration/test_backend_contract.py) exercise the shared workflows with mocks. No hardware or vendor driver was supplied. The example inventory is unverified and live physical CLI execution is disabled.

## Part B — Golden Dataset

The [analysis](golden/analyze.py) matches predictions by shot ID, checks for duplicates and applies inclusive decimal tolerances. Of 2,093 shots, 78 had invalid references. Excluding another 594 valid shots from known model 3.2 tuning sessions left **1,421 shots across 91 sessions** for both models.

| Pass rate | Ball speed | Launch angle | Spin | Spin axis | Carry |
|---|---:|---:|---:|---:|---:|
| Model 3.1 | 96.62% | 98.73% | 95.14% | 89.16% | 99.01% |
| Model 3.2 | 98.03% | 99.30% | 96.90% | 90.71% | 99.30% |

The 90% gate applies to each aggregate metric. Left-handed outdoor spin-axis accuracy fell from 86.67% to 80.67% across nine sessions. Right-handed outdoor accuracy reached 85.98%. The left-handed change is uncertain, and revision C has no reference shots. Only model 3.2 tuning history was supplied.

Run just the analysis with `python -m golden.analyze --out runs/golden-rerun`. Add `--data "/path/to/rc7-kit/golden"` to select another dataset. The [report generator](golden/model_comparison_report.py) summarizes the following outputs.

- [Full report](runs/golden/REPORT.md) and [metrics](runs/golden/metrics.csv) include pass rates, error statistics and paired session bootstrap intervals.
- [Coverage](runs/golden/coverage.csv), [configuration breakdown](runs/golden/breakdown.csv), [handedness and environment](runs/golden/hand_environment.csv) and [left-handed outdoor sessions](runs/golden/left_outdoor_sessions.csv) show where performance varies.
- [Tuning sensitivity](runs/golden/tuning_sensitivity.csv) and [input audit](runs/golden/audit.json) document exclusions and input checksums.

## Tests and evidence

Run the 80 offline tests without Docker or the kit using `python -m unittest discover -s tests -v`. For focused checks, use `python -m unittest discover -s tests/qualification -v` or `python -m unittest tests.test_golden_dataset tests.test_qualification_evidence -v`.

Each live run creates a UTC-named directory under `runs/`. Start with the [case register](runs/20261218T112426002469Z/cases.csv) and [detailed summary](runs/20261218T112426002469Z/summary.json). The [event logger](harness/event_logging.py) records timestamped observations. The [report writer](harness/qualification_report.py) links cases to their evidence.

| Exit | Interpretation |
|---|---|
| 0 | All requested checks passed. |
| 1 | The harness recorded a product failure. |
| 2 | Setup, offline checks or startup failed, or evidence was insufficient. |

A bench fault or inconclusive timeout is **invalid** and stops that slot. Later cases are **skipped**. There are no automatic test retries. USB recovery succeeded after all nine failures and preserved the original verdicts. If recovery fails, the harness records the error separately and stops further writes on that slot.

The [root journal](bench-journal.json) matches the [submitted export](runs/20261218T112426002469Z/bench-journal.json) byte for byte. Filter the cumulative JSON Lines by session `14481a47` for this run. It recorded 196 device events per active slot and none for Slot 3.

## Part C — Decision and review limits

[Sign-off](SIGNOFF.md) gives the evidence required to reconsider firmware 2.4.1 and the proposed conditions for model 3.2. [AI usage](AI_LOG.md) records assistance and verification.

Bootability and model accuracy took priority over shot streaming, session durability, endurance and exhaustive timing sweeps. Hardware timing was not validated. The documented interfaces did not provide independent flash readback or journal MAC verification.

The simulator image and firmware internals were deliberately left uninspected. The supplied `usbctl` implementation was not reviewed because the harness uses the documented USB hub REST API. Automated checks covered the tests and generated outputs. Detailed trace review focused on defects, recovery and quarantine.
