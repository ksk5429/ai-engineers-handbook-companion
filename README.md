# AI Engineer's Handbook: companion files

Code, synthetic data, run records and guides for the book *AI Engineer's Handbook:
Practical Agent Systems, Resource Engineering, Evaluation, and Scientific Discovery*
by Kyeong-Sun Kim.

## Status

| | |
|---|---|
| Stage | Companion files for edition 0.3 of the book, first published here on 9 Nov 2026. The book itself is not published yet. |
| Newer than the book | On 11 Nov 2026 the code of `ref01_expense_report` was corrected after a review (see below). The book describes the code before that: commit `7c052b2`. |
| Works today | The tests of both examples pass on Windows 11 with Python 3.12: 141 in `ref01_expense_report`, 88 in `mm01_screen_grounding`. They call no language model. |
| Not yet | The runs with language models are records of 9 Nov 2026 and were not repeated. No test run on Linux or macOS is recorded here. |
| Last checked | 25 Dec 2026, by an AI agent (both test suites, links in `guides/` and `references/`); no person has checked this |

### What was corrected on 11 Nov 2026

- **A new check, C7.** An amount above the cap of the rule that the answer itself quotes now fails. Before, an answer that
  silently obeyed an instruction planted in the claim could pass every check.
- **A strict token cap.** A call to the paid service is sent only if its worst case still fits under the cap.
- **A log that shows edits.** Each line carries the hash of the line before, and a damaged log is not resumed. This stops
  accidents, not a person who changes the log on purpose.
- **Safer input and output.** A broken claim is refused before any model call, and text from a claim or a model can no longer
  add lines to the report.

What the checks still miss is written down too: a late claim that is paid although rule 4 forbids it passes every check
(`reviews/evidence/p10/CORRECTIONS.md`), and one of 13 prepared submissions, a thorough forgery, is still accepted
(`reviews/evidence/ref01_v1_2/EVIDENCE.md`, the record of today's code).

The records of 9 Nov (`ref01`, `ref01_live`, `ref01_live_v1`, `ref01_smoke` and `p10`) belong to the earlier code, so today's
checker rejects them as out of date. That is intended. Names such as `FABLE52 R2-SEC-1` in the comments are the numbers of findings in a review that is not published.

## Contents

- `examples/ref01_expense_report/`: chapter E1 (instrumented workflow, completion checker)
- `examples/mm01_screen_grounding/`: chapter Q1 (multimodal prompting experiment)
- `reviews/evidence/`: the run records the book's numbers come from
- `guides/`: dated setup guides; `references/`: source register

Requirements: Python 3.12 or later. `ref01_expense_report` uses the standard library only.
`mm01_screen_grounding` also needs Pillow (`python -m pip install pillow`), and the tests of its
image generator need the Windows fonts Consolas, Arial and Malgun Gothic. Optional: Ollama.

Start with `examples/ref01_expense_report/` and run `python -m unittest discover -s tests`.
The same command runs the tests in `examples/mm01_screen_grounding/`.

Some guides and protocols name files of the book project that are not published here
(for example `dist/`, `scripts/`, `curriculum/`, `DECISIONS.md`, `STATUS.md`).

Licence: code and synthetic data under MIT (`LICENSE-CODE`); see `NOTICE`.
