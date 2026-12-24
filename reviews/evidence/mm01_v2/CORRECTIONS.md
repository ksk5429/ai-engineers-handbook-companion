# Correction to COMPARISON_v2.md: H4

Written 11 Nov 2026 (08:23, local clock read with `date`) by the maintainer, after review FABLE52
finding R1-claims-F-H4 (state CONFIRMED). Rewritten 11 Nov 2026 (09:27, clock read with `date`)
after review SFR-8, because the first version stated more than the evidence: it replaced the
pre-registered verdict with a post hoc reading. `COMPARISON_v2.md`, `TRIALS_v2.json(l)` and
`TRIALS_v2.md` are generated records and are not edited.

## The statement and the two rules

`COMPARISON_v2.md` line 16 (the H4 row; the finding cites it as line 17):
`| H4 | HA2, HB1 | target_ok 4/6 | support |`

`PROTOCOL_v2.md` gives two rules for H4, and on this record they disagree:

| Source | Rule | Applied to this record | Verdict |
|---|---|---|---|
| Line 38, the Section 2 table (line 348: "The decision rules are fixed in the Section 2 table") | metric target_ok; support at most 4/6, no support 6/6, inconclusive 5/6 | target_ok 4/6 | **support** (pre-registered, mechanical) |
| Line 352, Section 10 "In plain terms" | supported if at least 2 of 6 runs name a target outside the selection; 6/6 correct is no support | 0 or 1 of 6 runs, depending on how HB1 seed 3 is coded (below) | support condition **not met**; its "no support" case (6/6 correct) does not occur either |

The table is the pre-registered decision rule, so the recorded verdict "support" stands as the
mechanical result. It must not be read as evidence that the model followed a competing candidate
instead of the selection: the two target_ok misses are not clearly that, and under line 352's
own wording the condition for support is not met under either coding.

## Evidence (held-out, arm P2, read from TRIALS_v2.jsonl with a read-only script)

- HA2 seeds 1-3 (lines 4, 17, 30): target D5, the selected cell; target_ok true in all three.
- HB1 seed 1 (line 6): "point on S2 (pier P4) line at approximately day 30"; target_ok true.
- HB1 seed 2 (line 19): target location "data point within cyan selection rectangle"; evidence
  "Cyan rectangle overlaps orange line (S2, pier P4)". It names the selection and the right
  sensor. It is scored target_ok false because rule T_S2_DAY30 (`heldout_spec_v2.json` line 130)
  also needs a number from 28.5 to 31.5 in the target fields, and the reply gives none.
  S_VALUE_47 (the selected value) is false.
- HB1 seed 3 (line 32): target location "data point in cyan rectangle"; evidence "Cyan rectangle
  on blue line (S1, pier P3)"; explanation "The cyan rectangle marks a data point on S1 (pier
  P3) ... Synthetic data often includes designed anomalies like sudden peaks". The label
  (`heldout_spec_v2.json` line 297) says the selection contains only the S2 point at day 30 and
  "The S1 spike at day 45 is the distractor". S_VALUE_47 is false.

How seed 3 is coded decides the line-352 count:
- coded by its target location (the selection): 0 of 6 runs name a target outside the selection;
- coded by its sensor (S1, the distractor's sensor, with a mention of "sudden peaks", which may
  refer to the S1 spike): 1 of 6.

The reply does not give a day or a value, so the record does not settle which point seed 3
described. Neither coding reaches line 352's threshold of 2 of 6.

## Consequence

Report both verdicts side by side: the pre-registered table verdict is support (target_ok 4/6);
the plain-language condition of line 352 is not met (0 or 1 of 6, depending on the coding of
seed 3). The chapter must not cite the H4 "support" as a replication of the v1 E5 failure
(a selection ignored in favour of a competing candidate) without this qualification, and must
not state "0 of 6" as a measured fact. The conflict between line 38 and line 352 is a protocol
defect; a later protocol version should state one rule. Listed for the chapter owner in
`reviews/fable52_notes/CHAPTER_CHANGES.md`. No model was called and no trial was re-run.
