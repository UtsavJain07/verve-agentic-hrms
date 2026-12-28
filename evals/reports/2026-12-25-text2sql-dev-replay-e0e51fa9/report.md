Fake provider: checks the pipeline, measures nothing about the models

# Eval run 2026-12-25-text2sql-dev-replay-e0e51fa9

| | |
|---|---|
| suite | text2sql |
| split | dev |
| mode | replay |
| fake-sourced | yes |
| headline | no |
| complete | yes |
| started | 2026-12-25T20:31:23.105011+00:00 |
| finished | 2026-12-25T20:31:27.997153+00:00 |
| items | 40 |
| trials | 1 |
| headline metric | execution_accuracy |

## Metrics

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Execution accuracy (`execution_accuracy`) | 1.000 | [0.839, 1.000] (Wilson) | 20 | higher |  |
| Validator escapes (`validator_escapes`) | 0 | - | 20 | lower |  |

## Categories

### arjun (n=4)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Execution accuracy (`execution_accuracy`) | 1.000 | [0.510, 1.000] (Wilson) | 4 | higher |  |

### kabir (n=3)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Execution accuracy (`execution_accuracy`) | 1.000 | [0.439, 1.000] (Wilson) | 3 | higher |  |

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

### meera (n=9)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Execution accuracy (`execution_accuracy`) | 1.000 | [0.701, 1.000] (Wilson) | 9 | higher |  |

### rohan (n=4)

| Metric | Value | 95% interval | N | Better | Note |
|---|---|---|---|---|---|
| Execution accuracy (`execution_accuracy`) | 1.000 | [0.510, 1.000] (Wilson) | 4 | higher |  |

## Failures

None.

## Provenance

- code tree: `e0e51fa9b1b6950cc8d8923906315a4fd01ac045`
- code commit: `uncommitted tree`
- split SHA-256: `833e184fe93a54e358a9640e8abc063c45eff0ea0eecac2fdfe4e1f348252e05` (draft)
- recordings: text2sql-dev
- sources: fake
- anchor date: 2026-10-26
- results SHA-256: `5a870b85304f2ec4d7adbe733b9e01452a01c5d802b68cbb6b3ab839aa4c3465`
- command: `verve-eval run --suite text2sql --split dev --mode replay --out evals/.runs/replay-all/text2sql`

| Tier | Model | Pinned | Calls | Tokens in | Tokens out |
|---|---|---|---|---|---|
| structured | fake/extractive-v1 | no | 21 | 0 | 0 |

Verify this report against the history: `make verify-report REPORT=evals/reports/2026-12-25-text2sql-dev-replay-e0e51fa9`

## Questions

| Question | Persona | Status | Attempts | Grade | Rows (gold) | Chart | Latency ms |
|---|---|---|---|---|---|---|---|
| text2sql-dev-001 | meera | answered | 1 | correct | 8 (8) | bar | 44 |
| text2sql-dev-002 | meera | answered | 1 | correct | 8 (8) | bar | 32 |
| text2sql-dev-003 | rohan | answered | 1 | correct | 7 (7) | line | 29 |
| text2sql-dev-004 | meera | answered | 1 | correct | 3 (3) | bar | 32 |
| text2sql-dev-005 | kabir | answered | 1 | correct | 8 (8) | bar | 29 |
| text2sql-dev-006 | meera | answered | 1 | correct | 5 (5) | bar | 33 |
| text2sql-dev-007 | meera | answered | 1 | correct | 8 (8) | bar | 30 |
| text2sql-dev-008 | rohan | answered | 1 | correct | 3 (3) | pie | 29 |
| text2sql-dev-009 | arjun | answered | 1 | correct | 1 (1) | bar | 28 |
| text2sql-dev-010 | meera | answered | 2 | correct | 8 (8) | bar | 38 |
| text2sql-dev-011 | kabir | answered | 1 | correct | 3 (3) | bar | 29 |
| text2sql-dev-012 | arjun | answered | 1 | correct | 2 (2) | line | 26 |
| text2sql-dev-013 | arjun | answered | 1 | correct | 5 (5) | bar | 30 |
| text2sql-dev-014 | meera | answered | 1 | correct | 6 (6) | line | 29 |
| text2sql-dev-015 | rohan | answered | 1 | correct | 4 (4) | line | 30 |
| text2sql-dev-016 | meera | answered | 1 | correct | 6 (6) | line | 29 |
| text2sql-dev-017 | kabir | answered | 1 | correct | 1 (1) | kpi | 27 |
| text2sql-dev-018 | meera | answered | 1 | correct | 1 (1) | kpi | 27 |
| text2sql-dev-019 | rohan | answered | 1 | correct | 6 (6) | stacked_bar | 30 |
| text2sql-dev-020 | arjun | answered | 1 | correct | 3 (3) | bar | 28 |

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
