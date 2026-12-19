1. I used OpenAI Codex (GPT-6) to plan the tests, write and run the Python harness, and review the results.
2. I shared the brief, protocol docs, sample shots, serial logs and bench traces with Codex.
3. One suggestion from Codex changed where I cut power during the update.
    “The serial logs show the 52% cut happened before the partition-layout message, so I’ll use the observed message timing to target that operation more closely.”
4. Testing at 57% and 59% exposed a boot loop on all three active devices.
5. I checked the bootloader's bank selection in the serial logs against REST diagnostics and used the bench journal to confirm when power was cut.
6. Codex's first calculation used floats. Subtracting 1.4 from 4.4 gave 3.0000000000000004, so a shot right at the limit failed.
7. I switched to Decimal and added a test that checks both limits and a value just outside the tolerance.
8. I kept the simulator image and firmware internals out of the AI session to test the device through its documented interfaces.
