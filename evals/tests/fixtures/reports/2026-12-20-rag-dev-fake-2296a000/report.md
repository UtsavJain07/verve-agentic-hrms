Fake provider: checks the pipeline, measures nothing about the models

# Eval run 2026-12-20-rag-dev-fake-2296a000

| | |
|---|---|
| suite | rag |
| split | dev |
| mode | fake |
| fake-sourced | yes |
| headline | no |
| complete | yes |
| started | 2026-12-20T09:30:00+00:00 |
| finished | 2026-12-20T09:33:00+00:00 |
| items | 6 |
| trials | 1 |
| headline metric | recall@5 |

## Metrics

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Recall@5 (`recall@5`) | 1.000 | [1.000, 1.000] (bootstrap) | 4 | higher |  |
| MRR@10 (`mrr@10`) | 1.000 | [1.000, 1.000] (bootstrap) | 4 | higher |  |
| nDCG@10 (`ndcg@10`) | 1.000 | [1.000, 1.000] (bootstrap) | 4 | higher |  |
| ACL leaks (`acl_leaks`) | 0 | - | 7 | lower |  |
| Abstention F1 (`abstention_f1`) | 1.000 | [1.000, 1.000] (bootstrap) | 6 | higher |  |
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

### answerable (n=4)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Recall@5 (`recall@5`) | 1.000 | [1.000, 1.000] (bootstrap) | 4 | higher |  |
| ACL leaks (`acl_leaks`) | 0 | - | 4 | lower |  |

### unanswerable (n=1)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| ACL leaks (`acl_leaks`) | 0 | - | 1 | lower |  |

## Failures

- `rag-dev-053-control` trial 0 (acl_control): wrong_abstention:abstained

## Provenance

- code tree: `2296a0004e2212492dd64f665b9d1ba6c80514ca`
- code commit: `uncommitted tree`
- split SHA-256: `bfe4b0140378827f67a37cdb05835d73385f8ca796b11493c42accdb67ccf92d` (draft)
- recordings: none
- sources: fake
- anchor date: 2026-10-26
- results SHA-256: `7437a93c08ddb04702d2c3954fe0d7d64ebe9a2e78d8eca6b495f88f2e7147e6`
- command: `verve-eval`

| Tier | Model | Pinned | Calls | Tokens in | Tokens out |
|---|---|---|---|---|---|
| embed | fake/hash-384-v1 | no | 31 | 0 | 0 |
| rerank | fake/lexical-v1 | no | 22 | 0 | 0 |
| stream | fake/extractive-v1 | no | 4 | 0 | 0 |

Verify this report against the history: `make verify-report REPORT=evals/reports/2026-12-20-rag-dev-fake-2296a000`
