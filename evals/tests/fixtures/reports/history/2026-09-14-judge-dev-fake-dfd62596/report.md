Fake provider: checks the pipeline, measures nothing about the models

# Eval run 2026-09-14-judge-dev-fake-dfd62596

| | |
|---|---|
| suite | judge |
| split | dev |
| mode | fake |
| fake-sourced | yes |
| headline | no |
| complete | yes |
| started | 2026-09-14T09:30:00+00:00 |
| finished | 2026-09-14T09:33:00+00:00 |
| items | 6 |
| trials | 1 |
| headline metric | kappa_correctness |

## Metrics

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Judge agreement, correctness (`kappa_correctness`) | 1.000 | [1.000, 1.000] (bootstrap) | 6 | higher | judge-dev tunes the rubric: never quotable |
| Judge agreement, grounded (`kappa_grounded`) | 0.333 | [0.000, 1.000] (bootstrap) | 6 | higher | judge-dev tunes the rubric: never quotable |
| Judge calls failed (`judge_failed`) | 0 | - | 6 | lower |  |
| Skipped: same model family (`skipped_same_family`) | 0 | - | 6 | lower |  |

## Categories

### agent (n=2)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Judge calls failed (`judge_failed`) | 0 | - | 2 | lower |  |
| Skipped: same model family (`skipped_same_family`) | 0 | - | 2 | lower |  |

### e2e (n=2)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Judge calls failed (`judge_failed`) | 0 | - | 2 | lower |  |
| Skipped: same model family (`skipped_same_family`) | 0 | - | 2 | lower |  |

### rag (n=2)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Judge calls failed (`judge_failed`) | 0 | - | 2 | lower |  |
| Skipped: same model family (`skipped_same_family`) | 0 | - | 2 | lower |  |

## Failures

- `jd-dev-002` trial 0 (e2e): judged
- `jd-dev-006` trial 0 (rag): judged

## Provenance

- code tree: `dfd625966124e28aace00566aa654766aa4c0301`
- code commit: `uncommitted tree`
- split SHA-256: `77bd12f1f14d6e2635400fb2f96f8328fbb6897ee411ccaa2a465a98c77a2d0f` (draft)
- recordings: none
- sources: fake
- anchor date: 2026-10-26
- results SHA-256: `bc2425c211161b1df5ef3658d0d26ccec81fe5b69bd81d0133ee48c5f9fa838f`
- command: `verve-eval`
- judge: fake/extractive-v1, prompt `fdef9ecb636f92dd08a635a20e27f5f40444199e90d83ce80c22650b92814c60`, calibration none yet

| Tier | Model | Pinned | Calls | Tokens in | Tokens out |
|---|---|---|---|---|---|
| judge | fake/extractive-v1 | no | 6 | 3179 | 174 |

Verify this report against the history: `make verify-report REPORT=evals/reports/2026-09-14-judge-dev-fake-dfd62596`

## Agreement with the owner

This run tunes the rubric on judge-dev: its figures are never quotable.

Items both labelled and judged: 6.

Correctness (rows: the owner; columns: the judge):

| Owner | incorrect | partial | correct |
| --- | --- | --- | --- |
| incorrect | 1 | 0 | 0 |
| partial | 0 | 2 | 0 |
| correct | 0 | 0 | 3 |

Grounded:

| | Judge grounded | Judge not grounded |
| --- | --- | --- |
| Owner grounded | 3 | 0 |
| Owner not grounded | 2 | 1 |

Unsupported sentences, F1 of the judge's list against the owner's (never quoted): 0.400.

Prompt SHA-256: `fdef9ecb636f92dd08a635a20e27f5f40444199e90d83ce80c22650b92814c60`.
