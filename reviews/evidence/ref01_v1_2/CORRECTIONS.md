# Correction to RECORD.md: one run did not finish

Written on 25 Dec 2026 by an AI agent during a review of this repository. No person has checked it.
The recorded files are not edited.

`RECORD.md` and `EVIDENCE.md` say that all 10 constructed cases reached their expected status. Nine of
them did, and their runs are complete. The tenth, `runs/20261111T010657696736Z-schema_violation`, wrote
the expected verdict ("failed") and then stopped before the run was finished:

- it has no `report.md` and no `run.json`;
- `events.jsonl` has 9 lines, but `events.head` counts 8, and a file `events.head.tmp` that counts 9 was
  left behind. The example's own log check rejects this run for that reason.

`evidence.py` did not notice this. It compares only the verdict, and a crash of the program ends with
exit code 1, the same code as the status "failed".

**Probable cause.** On Windows a file cannot be replaced while another program holds it open, for
example a virus scanner. `docassist/runlog.py` replaces `events.head` after every event and does not try
a second time. The record keeps no error text, so this cause is inferred. A test on 25 Dec 2026 with
`events.head` held open at the ninth event left the same three files with the same counts.

**Repeated.** The same case was run again on 25 Dec 2026 with the same code, in a copy
(`python -B -S run.py --case schema_violation`). It finished: status "failed", 12 events, `report.md` and
`run.json` present.

**Not corrected yet.** The code is unchanged, because this record belongs to exactly this code. A later
version should try the replacement again, give a crash its own exit code, and count a case as expected
only when its run is complete.
