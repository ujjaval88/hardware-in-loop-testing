# RC-7 defect evidence

The [18 December 1x regression](runs/20261218T112426002469Z/cases.csv) reproduced both release blockers on A, B and C. Compare the [57% console](runs/20261218T112426002469Z/slot-1/partition/serial.log), [59% console](runs/20261218T112426002469Z/slot-2/post/serial.log) and [95% diagnostics](runs/20261218T112426002469Z/slot-4/late/events.jsonl). USB recovery succeeded after all nine failures. Final provisioning restored both banks on all three devices.

## FW-01 · Boot loop following interruption during partition change

**Critical · firmware · release blocker.** Reproduced on A, B and C (slots 1, 2 and 4). A field device cannot reach the application or initiate an app-based rollback.

1. Verify both banks are valid 2.3.9, boot A, model 3.1. Start a normal upgrade to 2.4.1 on B.
2. Observe the partition-layout serial message and cut power at 57% or 59% writing. Restore power. Observe serial boot attempts before USB intervention.
3. For one slot on any platform, run `python run_all.py --backend simulator --interrupt 1 --point partition` and repeat with `--point post`. On Windows, run `.\run-hil.cmd interrupt --points partition post` to repeat. The harness performs USB cleanup following failure.

Expected a valid boot, with fallback to the previous bank after three failed attempts according to the protocol. Instead B repeatedly reports bad filesystem geometry and fails to mount root. Serial boot environment reads active B, upgrade_available 0, bootcount 0. Watchdog resets repeatedly select B. These observations do not establish why the bootloader state was written.

See the [57% trace](runs/20261218T112426002469Z/slot-1/partition/serial.log) and [59% recovery log](runs/20261218T112426002469Z/slot-2/post/events.jsonl).

## FW-02 · Bootloader selects a bank marked incomplete

**Critical · firmware · release blocker.** Affects slots 1, 2 and 4. The application reports ready on an image whose integrity cannot be established.

1. Start from the same known-good state. Run `python run_all.py --backend simulator --interrupt 1 --point late` for Slot 1. On Windows, run `.\run-hil.cmd interrupt --points late`.
2. Interrupt at 95% writing. Compare the bootloader selection, running firmware and bank validity.

Expected A to remain bootable and selected until B is complete and verified. Instead the [serial trace](runs/20261218T112426002469Z/slot-2/late/serial.log) selects B. The [API trace](runs/20261218T112426002469Z/slot-2/late/events.jsonl) reports 2.4.1 running on incomplete B while A is valid. See [all three results](runs/20261218T112426002469Z/summary.json). This is an observable integrity inconsistency. Firmware readback is unavailable and actual byte corruption has not been proven. FW-01 and FW-02 may share a cause.

## BENCH-01 · Intermittent loss of current on outlet 3

**High · suspected bench fault · slot quarantined.** The [four-slot control](runs/20261216T034228919511Z/summary.json) passed before quarantine. During a [mixed-bank USB restore](runs/20261216T034619130262Z/slot-3/events.jsonl), the outlet failed to sustain normal current. On a PDU cycle immediately following a successful USB restore the outlet reported on with 0–5 mA, without a new boot. Expect normal boot current and console output. [Isolated repeat](runs/20261216T035321400052Z/slot-3/events.jsonl). Independently verify power delivery before returning this slot to service. Excluded from RC-7 product failure counts.
