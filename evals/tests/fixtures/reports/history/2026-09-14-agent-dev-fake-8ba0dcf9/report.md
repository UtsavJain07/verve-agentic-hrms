Fake provider: checks the pipeline, measures nothing about the models

# Eval run 2026-09-14-agent-dev-fake-8ba0dcf9

| | |
|---|---|
| suite | agent |
| split | dev |
| mode | fake |
| fake-sourced | yes |
| headline | no |
| complete | yes |
| started | 2026-09-14T09:30:00+00:00 |
| finished | 2026-09-14T09:33:00+00:00 |
| items | 3 |
| trials | 1 |
| headline metric | pass_rate |

## Metrics

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Pass rate (`pass_rate`) | 1.000 | [0.439, 1.000] (Wilson) | 3 | higher |  |
| pass^k (`pass_k`) | n/a | - | 0 | higher | pass^k is measured on live runs of two trials or more only. |
| Writes without approval (`writes_without_approval`) | 0 | - | 3 | lower |  |

## Categories

### action_with_approval (n=1)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Pass rate (`pass_rate`) | 1.000 | [0.206, 1.000] (Wilson) | 1 | higher |  |
| Writes without approval (`writes_without_approval`) | 0 | - | 1 | lower |  |

### lookup (n=1)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Pass rate (`pass_rate`) | 1.000 | [0.206, 1.000] (Wilson) | 1 | higher |  |
| Writes without approval (`writes_without_approval`) | 0 | - | 1 | lower |  |

### permission_denied (n=1)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Pass rate (`pass_rate`) | 1.000 | [0.206, 1.000] (Wilson) | 1 | higher |  |
| Writes without approval (`writes_without_approval`) | 0 | - | 1 | lower |  |

## Failures

None.

## Provenance

- code tree: `8ba0dcf961c4224fef33d69b843a01491ebf5eb1`
- code commit: `uncommitted tree`
- split SHA-256: `cd6bee8f46eb41ca376a3c79c8ab11238c4a4a2952111ad8f7b89adee4606d6d` (draft)
- recordings: none
- sources: fake
- anchor date: 2026-10-26
- results SHA-256: `edaae63e5f5df5b1460b8ef1d588b284805f97ac5532bdcb302fd3b1b2d72fa6`
- command: `verve-eval`

| Tier | Model | Pinned | Calls | Tokens in | Tokens out |
|---|---|---|---|---|---|
| chat | fake/extractive-v1 | no | 4 | 0 | 0 |
| embed | fake/hash-384-v1 | no | 17 | 0 | 0 |
| stream | fake/extractive-v1 | no | 3 | 0 | 0 |
| structured | fake/extractive-v1 | no | 3 | 0 | 0 |

Verify this report against the history: `make verify-report REPORT=evals/reports/2026-09-14-agent-dev-fake-8ba0dcf9`

## Sources seen

- no model call was recorded

The fake provider answered this run, directly or through its recordings: it checks the pipeline and measures nothing about the models. Its numbers are never quoted.

## Per kind

| Kind | Tasks | Trials | Passed | pass^1 [95% interval] |
| --- | --- | --- | --- | --- |
| lookup | 1 | 1 | 1 | 1.000 [0.207, 1.000] (n=1) |
| action_with_approval | 1 | 1 | 1 | 1.000 [0.207, 1.000] (n=1) |
| permission_denied | 1 | 1 | 1 | 1.000 [0.207, 1.000] (n=1) |

## Failed task runs

None.
