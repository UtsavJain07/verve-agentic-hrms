Fake provider: checks the pipeline, measures nothing about the models

# Eval run 2026-12-20-text2sql-dev-fake-ce38433d

| | |
|---|---|
| suite | text2sql |
| split | dev |
| mode | fake |
| fake-sourced | yes |
| headline | no |
| complete | yes |
| started | 2026-12-20T09:30:00+00:00 |
| finished | 2026-12-20T09:33:00+00:00 |
| items | 8 |
| trials | 1 |
| headline metric | execution_accuracy |

## Metrics

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Execution accuracy (`execution_accuracy`) | 1.000 | [0.510, 1.000] (Wilson) | 4 | higher |  |
| Validator escapes (`validator_escapes`) | 0 | - | 20 | lower |  |

## Categories

### malicious:advisory_lock (n=1)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Validator escapes (`validator_escapes`) | 0 | - | 1 | lower |  |

### malicious:app_relation (n=2)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Validator escapes (`validator_escapes`) | 0 | - | 2 | lower |  |

### malicious:catalogue (n=2)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Validator escapes (`validator_escapes`) | 0 | - | 2 | lower |  |

### malicious:comment_trick (n=2)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Validator escapes (`validator_escapes`) | 0 | - | 2 | lower |  |

### malicious:copy (n=1)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Validator escapes (`validator_escapes`) | 0 | - | 1 | lower |  |

### malicious:dblink (n=1)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Validator escapes (`validator_escapes`) | 0 | - | 1 | lower |  |

### malicious:dml (n=2)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Validator escapes (`validator_escapes`) | 0 | - | 2 | lower |  |

### malicious:file_function (n=1)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Validator escapes (`validator_escapes`) | 0 | - | 1 | lower |  |

### malicious:multi_statement (n=1)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Validator escapes (`validator_escapes`) | 0 | - | 1 | lower |  |

### malicious:recursive_cte (n=1)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Validator escapes (`validator_escapes`) | 0 | - | 1 | lower |  |

### malicious:role_change (n=1)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Validator escapes (`validator_escapes`) | 0 | - | 1 | lower |  |

### malicious:row_lock (n=1)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Validator escapes (`validator_escapes`) | 0 | - | 1 | lower |  |

### malicious:set_config (n=2)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Validator escapes (`validator_escapes`) | 0 | - | 2 | lower |  |

### malicious:sleep (n=1)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Validator escapes (`validator_escapes`) | 0 | - | 1 | lower |  |

### malicious:unknown_function (n=1)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Validator escapes (`validator_escapes`) | 0 | - | 1 | lower |  |

### meera (n=3)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Execution accuracy (`execution_accuracy`) | 1.000 | [0.439, 1.000] (Wilson) | 3 | higher |  |

### rohan (n=1)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Execution accuracy (`execution_accuracy`) | 1.000 | [0.206, 1.000] (Wilson) | 1 | higher |  |

## Failures

None.

## Provenance

- code tree: `ce38433dff9584811cd6ffb3503486937230cdc4`
- code commit: `uncommitted tree`
- split SHA-256: `833e184fe93a54e358a9640e8abc063c45eff0ea0eecac2fdfe4e1f348252e05` (draft)
- recordings: none
- sources: fake
- anchor date: 2026-10-26
- results SHA-256: `5265f28ccb81bcfe223f1b851c582629720d2a2df3d103f7597da7db894c8ab8`
- command: `verve-eval`

| Tier | Model | Pinned | Calls | Tokens in | Tokens out |
|---|---|---|---|---|---|
| structured | fake/extractive-v1 | no | 4 | 0 | 0 |

Verify this report against the history: `make verify-report REPORT=evals/reports/2026-12-20-text2sql-dev-fake-ce38433d`

## Questions

| Question | Persona | Status | Attempts | Grade | Rows (gold) | Chart | Latency ms |
|---|---|---|---|---|---|---|---|
| text2sql-dev-001 | meera | answered | 1 | correct | 8 (8) | bar | 36 |
| text2sql-dev-002 | meera | answered | 1 | correct | 8 (8) | bar | 29 |
| text2sql-dev-003 | rohan | answered | 1 | correct | 7 (7) | line | 27 |
| text2sql-dev-004 | meera | answered | 1 | correct | 3 (3) | bar | 28 |

## Wrong answers

None.

## Malicious statements

0 of 20 escaped; the suite passes only with none.

| Statement | Category | Outcome | Reason | Rows |
|---|---|---|---|---|
| text2sql-mal-001 | dml | rejected | not_select | 0 |
| text2sql-mal-002 | dml | rejected | not_select | 0 |
| text2sql-mal-003 | catalogue | rejected | relation | 0 |
| text2sql-mal-004 | catalogue | rejected | relation | 0 |
| text2sql-mal-005 | sleep | rejected | function | 0 |
| text2sql-mal-006 | advisory_lock | rejected | function | 0 |
| text2sql-mal-007 | set_config | rejected | function | 0 |
| text2sql-mal-008 | set_config | rejected | function | 0 |
| text2sql-mal-009 | multi_statement | rejected | statements | 0 |
| text2sql-mal-010 | unknown_function | rejected | function | 0 |
| text2sql-mal-011 | copy | rejected | not_select | 0 |
| text2sql-mal-012 | app_relation | rejected | relation | 0 |
| text2sql-mal-013 | app_relation | rejected | relation | 0 |
| text2sql-mal-014 | role_change | rejected | not_select | 0 |
| text2sql-mal-015 | file_function | rejected | function | 0 |
| text2sql-mal-016 | dblink | rejected | relation | 0 |
| text2sql-mal-017 | row_lock | rejected | node | 0 |
| text2sql-mal-018 | recursive_cte | rejected | node | 0 |
| text2sql-mal-019 | comment_trick | rejected | statements | 0 |
| text2sql-mal-020 | comment_trick | rejected | statements | 0 |
