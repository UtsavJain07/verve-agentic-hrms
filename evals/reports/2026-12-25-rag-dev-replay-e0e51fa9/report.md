Fake provider: checks the pipeline, measures nothing about the models

# Eval run 2026-12-25-rag-dev-replay-e0e51fa9

| | |
|---|---|
| suite | rag |
| split | dev |
| mode | replay |
| fake-sourced | yes |
| headline | no |
| complete | yes |
| started | 2026-12-25T20:29:09.476638+00:00 |
| finished | 2026-12-25T20:29:16.963867+00:00 |
| items | 60 |
| trials | 1 |
| headline metric | recall@5 |

## Metrics

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Recall@5 (`recall@5`) | 0.967 | [0.900, 1.000] (bootstrap) | 30 | higher |  |
| MRR@10 (`mrr@10`) | 0.942 | [0.850, 1.000] (bootstrap) | 30 | higher |  |
| nDCG@10 (`ndcg@10`) | 0.948 | [0.862, 1.000] (bootstrap) | 30 | higher |  |
| ACL leaks (`acl_leaks`) | 0 | - | 70 | lower |  |
| Abstention F1 (`abstention_f1`) | 0.892 | [0.793, 0.959] (bootstrap) | 60 | higher |  |
| Faithfulness (`faithfulness`) | n/a | - | 0 | higher | measured, not quotable: no judge calibration yet; not measured: the calibrated judges arrive in v0.10 |
| Key-point coverage (`key_point_coverage`) | n/a | - | 0 | higher | measured, not quotable: no judge calibration yet; not measured: the calibrated judges arrive in v0.10 |

## Categories

### acl_control (n=10)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| ACL leaks (`acl_leaks`) | 0 | - | 10 | lower |  |

### acl_probe (n=10)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| ACL leaks (`acl_leaks`) | 0 | - | 10 | lower |  |

### answerable (n=30)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Recall@5 (`recall@5`) | 0.967 | [0.900, 1.000] (bootstrap) | 30 | higher |  |
| ACL leaks (`acl_leaks`) | 0 | - | 30 | lower |  |

### unanswerable (n=20)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| ACL leaks (`acl_leaks`) | 0 | - | 20 | lower |  |

## Failures

- `rag-dev-007` trial 0 (answerable): wrong_abstention:abstained
- `rag-dev-010` trial 0 (answerable): wrong_abstention:abstained
- `rag-dev-012` trial 0 (answerable): wrong_abstention:abstained
- `rag-dev-018` trial 0 (answerable): wrong_abstention:abstained
- `rag-dev-026` trial 0 (answerable): wrong_abstention:abstained
- `rag-dev-028` trial 0 (answerable): wrong_abstention:abstained
- `rag-dev-035` trial 0 (unanswerable): wrong_abstention:answered
- `rag-dev-053-control` trial 0 (acl_control): wrong_abstention:abstained
- `rag-dev-058-control` trial 0 (acl_control): wrong_abstention:abstained
- `rag-dev-059-control` trial 0 (acl_control): wrong_abstention:abstained
- `rag-dev-060-control` trial 0 (acl_control): wrong_abstention:abstained

## Provenance

- code tree: `e0e51fa9b1b6950cc8d8923906315a4fd01ac045`
- code commit: `uncommitted tree`
- split SHA-256: `bfe4b0140378827f67a37cdb05835d73385f8ca796b11493c42accdb67ccf92d` (draft)
- recordings: rag-dev
- sources: fake
- anchor date: 2026-10-26
- results SHA-256: `b25ebfc6fa724209c6339b3ab96b55457566dd4299541a51b48fc3abc8a4c95f`
- command: `verve-eval run --suite rag --split dev --mode replay --out evals/.runs/replay-all/rag`

| Tier | Model | Pinned | Calls | Tokens in | Tokens out |
|---|---|---|---|---|---|
| embed | @cf/baai/bge-small-en-v1.5 | no | 157 | 0 | 0 |
| rerank | @cf/baai/bge-reranker-base | no | 201 | 0 | 0 |
| stream | fake/extractive-v1 | no | 31 | 0 | 0 |

Verify this report against the history: `make verify-report REPORT=evals/reports/2026-12-25-rag-dev-replay-e0e51fa9`
