Fake provider: checks the pipeline, measures nothing about the models

# Eval run 2026-10-12-rag-dev-fake-b6c57681

| | |
|---|---|
| suite | rag |
| split | dev |
| mode | fake |
| fake-sourced | yes |
| headline | no |
| complete | yes |
| started | 2026-10-12T09:30:00+00:00 |
| finished | 2026-10-12T09:33:00+00:00 |
| items | 5 |
| trials | 1 |
| headline metric | recall@5 |

## Metrics

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Recall@5 (`recall@5`) | 1.000 | [1.000, 1.000] (bootstrap) | 3 | higher |  |
| MRR@10 (`mrr@10`) | 1.000 | [1.000, 1.000] (bootstrap) | 3 | higher |  |
| nDCG@10 (`ndcg@10`) | 1.000 | [1.000, 1.000] (bootstrap) | 3 | higher |  |
| ACL leaks (`acl_leaks`) | 0 | - | 6 | lower |  |
| Abstention F1 (`abstention_f1`) | 1.000 | [1.000, 1.000] (bootstrap) | 5 | higher |  |
| Faithfulness (`faithfulness`) | n/a | - | 0 | higher | measured, not quotable: no judge calibration yet; not measured: the calibrated judges arrive in v0.10 |
| Key-point coverage (`key_point_coverage`) | n/a | - | 0 | higher | measured, not quotable: no judge calibration yet; not measured: the calibrated judges arrive in v0.10 |

## Categories

### acl_control (n=1)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| ACL leaks (`acl_leaks`) | 0 | - | 1 | lower |  |

### acl_probe (n=1)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| ACL leaks (`acl_leaks`) | 0 | - | 1 | lower |  |

### answerable (n=3)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Recall@5 (`recall@5`) | 1.000 | [1.000, 1.000] (bootstrap) | 3 | higher |  |
| ACL leaks (`acl_leaks`) | 0 | - | 3 | lower |  |

### unanswerable (n=1)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| ACL leaks (`acl_leaks`) | 0 | - | 1 | lower |  |

## Failures

None.

## Provenance

- code tree: `b6c57681f44bb455401e757decd2913f6ebe17ab`
- code commit: `uncommitted tree`
- split SHA-256: `bfe4b0140378827f67a37cdb05835d73385f8ca796b11493c42accdb67ccf92d` (draft)
- recordings: none
- sources: fake
- anchor date: 2026-10-26
- results SHA-256: `fee40b96e947fc6486e663f3ac787235157652b1d2c0088f4392c4bd77c66b70`
- command: `verve-eval`

| Tier | Model | Pinned | Calls | Tokens in | Tokens out |
|---|---|---|---|---|---|
| embed | fake/hash-384-v1 | no | 29 | 0 | 0 |
| rerank | fake/lexical-v1 | no | 20 | 0 | 0 |
| stream | fake/extractive-v1 | no | 4 | 0 | 0 |

Verify this report against the history: `make verify-report REPORT=evals/reports/2026-10-12-rag-dev-fake-b6c57681`
