# AI Engineer's Handbook: companion files

Code, synthetic data, run records and guides for the book *AI Engineer's Handbook:
Practical Agent Systems, Resource Engineering, Evaluation, and Scientific Discovery*
by Kyeong-Sun Kim.

## Status

| | |
|---|---|
| Stage | Companion files for edition 0.1 of the book, published here on 9 Nov 2026. The book cites them, so file names, numbers and run records stay as they are. |
| Works today | The tests of both examples pass on Windows 10 with Python 3.12.10: 73 in `ref01_expense_report`, 87 in `mm01_screen_grounding` (Pillow 12.0.0). They call no language model. |
| Not yet | The runs with language models are records of 9 Nov 2026 and were not repeated. No test run on Linux or macOS is recorded here. |
| Last checked | 25 Dec 2026, by an AI agent (both test suites, links in `guides/` and `references/`); no person has checked this |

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
