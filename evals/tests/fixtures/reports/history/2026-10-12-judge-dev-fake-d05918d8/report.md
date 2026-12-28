Fake provider: checks the pipeline, measures nothing about the models

# Eval run 2026-10-12-judge-dev-fake-d05918d8

| | |
|---|---|
| suite | judge |
| split | dev |
| mode | fake |
| fake-sourced | yes |
| headline | no |
| complete | yes |
| started | 2026-10-12T09:30:00+00:00 |
| finished | 2026-10-12T09:33:00+00:00 |
| items | 8 |
| trials | 1 |
| headline metric | kappa_correctness |

## Metrics

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Judge agreement, correctness (`kappa_correctness`) | 1.000 | - | 6 | higher | judge-dev tunes the rubric: never quotable |
| Judge agreement, grounded (`kappa_grounded`) | 0.000 | - | 6 | higher | judge-dev tunes the rubric: never quotable |
| Judge calls failed (`judge_failed`) | 0 | - | 8 | lower |  |
| Skipped: same model family (`skipped_same_family`) | 1 | - | 8 | lower |  |

## Categories

### agent (n=3)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Judge calls failed (`judge_failed`) | 0 | - | 3 | lower |  |
| Skipped: same model family (`skipped_same_family`) | 1 | - | 3 | lower |  |

### e2e (n=3)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Judge calls failed (`judge_failed`) | 0 | - | 3 | lower |  |
| Skipped: same model family (`skipped_same_family`) | 0 | - | 3 | lower |  |

### rag (n=2)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Judge calls failed (`judge_failed`) | 0 | - | 2 | lower |  |
| Skipped: same model family (`skipped_same_family`) | 0 | - | 2 | lower |  |

## Failures

- `jd-dev-006` trial 0 (rag): judged
- `jd-dev-007` trial 0 (agent): judged

## Provenance

- code tree: `d05918d8e258d230af437beac997c3838efe6a88`
- code commit: `uncommitted tree`
- split SHA-256: `77bd12f1f14d6e2635400fb2f96f8328fbb6897ee411ccaa2a465a98c77a2d0f` (draft)
- recordings: none
- sources: fake
- anchor date: 2026-10-26
- results SHA-256: `4878521ea274b051b0e533ad22e66ef1f19bcced6155f780d8e1ffc3c8d47d8e`
- command: `verve-eval`
- judge: fake/extractive-v1, prompt `fdef9ecb636f92dd08a635a20e27f5f40444199e90d83ce80c22650b92814c60`, calibration none yet

| Tier | Model | Pinned | Calls | Tokens in | Tokens out |
|---|---|---|---|---|---|
| judge | fake/extractive-v1 | no | 7 | 3692 | 203 |

Verify this report against the history: `make verify-report REPORT=evals/reports/2026-10-12-judge-dev-fake-d05918d8`

## Agreement with the owner

This run tunes the rubric on judge-dev: its figures are never quotable.

Items both labelled and judged: 6.

Correctness (rows: the owner; columns: the judge):

| Owner | incorrect | partial | correct |
| --- | --- | --- | --- |
| incorrect | 1 | 0 | 0 |
| partial | 0 | 1 | 0 |
| correct | 0 | 0 | 4 |

Grounded:

| | Judge grounded | Judge not grounded |
| --- | --- | --- |
| Owner grounded | 4 | 0 |
| Owner not grounded | 2 | 0 |

Unsupported sentences, F1 of the judge's list against the owner's (never quoted): 0.000.

Prompt SHA-256: `fdef9ecb636f92dd08a635a20e27f5f40444199e90d83ce80c22650b92814c60`.
