Fake provider: checks the pipeline, measures nothing about the models

# Eval run 2026-12-25-judge-dev-fake-e0e51fa9

| | |
|---|---|
| suite | judge |
| split | dev |
| mode | fake |
| fake-sourced | yes |
| headline | no |
| complete | yes |
| started | 2026-12-25T20:31:33.852637+00:00 |
| finished | 2026-12-25T20:31:33.890364+00:00 |
| items | 12 |
| trials | 1 |
| headline metric | kappa_correctness |

## Metrics

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Judge agreement, correctness (`kappa_correctness`) | 1.000 | [1.000, 1.000] (bootstrap) | 9 | higher | judge-dev tunes the rubric: never quotable |
| Judge agreement, grounded (`kappa_grounded`) | 0.270 | [0.000, 0.780] (bootstrap) | 9 | higher | judge-dev tunes the rubric: never quotable |
| Judge calls failed (`judge_failed`) | 0 | - | 12 | lower |  |
| Skipped: same model family (`skipped_same_family`) | 1 | - | 12 | lower |  |

## Categories

### agent (n=4)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Judge calls failed (`judge_failed`) | 0 | - | 4 | lower |  |
| Skipped: same model family (`skipped_same_family`) | 1 | - | 4 | lower |  |

### e2e (n=4)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Judge calls failed (`judge_failed`) | 0 | - | 4 | lower |  |
| Skipped: same model family (`skipped_same_family`) | 0 | - | 4 | lower |  |

### rag (n=4)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Judge calls failed (`judge_failed`) | 0 | - | 4 | lower |  |
| Skipped: same model family (`skipped_same_family`) | 0 | - | 4 | lower |  |

## Failures

- `jd-dev-002` trial 0 (e2e): judged
- `jd-dev-006` trial 0 (rag): judged
- `jd-dev-007` trial 0 (agent): judged

## Provenance

- code tree: `e0e51fa9b1b6950cc8d8923906315a4fd01ac045`
- code commit: `uncommitted tree`
- split SHA-256: `77bd12f1f14d6e2635400fb2f96f8328fbb6897ee411ccaa2a465a98c77a2d0f` (draft)
- recordings: none
- sources: fake
- anchor date: 2026-10-26
- results SHA-256: `67f374b4fd9fe6ac71677602e39478dec641a8bcec7c0ec20f41d11199337f8f`
- command: `verve-eval run --suite judge --split dev --mode fake --items evals/tests/fixtures/judge/labels_synthetic.jsonl --out evals/.runs/replay-all/judge`
- judge: fake/extractive-v1, prompt `fdef9ecb636f92dd08a635a20e27f5f40444199e90d83ce80c22650b92814c60`, calibration none yet

| Tier | Model | Pinned | Calls | Tokens in | Tokens out |
|---|---|---|---|---|---|
| judge | fake/extractive-v1 | no | 11 | 5814 | 319 |

Verify this report against the history: `make verify-report REPORT=evals/reports/2026-12-25-judge-dev-fake-e0e51fa9`

## Agreement with the owner

This run tunes the rubric on judge-dev: its figures are never quotable.

Items both labelled and judged: 9.

Correctness (rows: the owner; columns: the judge):

| Owner | incorrect | partial | correct |
| --- | --- | --- | --- |
| incorrect | 2 | 0 | 0 |
| partial | 0 | 2 | 0 |
| correct | 0 | 0 | 5 |

Grounded:

| | Judge grounded | Judge not grounded |
| --- | --- | --- |
| Owner grounded | 5 | 0 |
| Owner not grounded | 3 | 1 |

Unsupported sentences, F1 of the judge's list against the owner's (never quoted): 0.286.

Prompt SHA-256: `fdef9ecb636f92dd08a635a20e27f5f40444199e90d83ce80c22650b92814c60`.
