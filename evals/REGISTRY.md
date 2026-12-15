# Eval registry

The eval suites, their splits and the state of each. A split's SHA-256 is computed over its items
sorted by id, each item's keys sorted, UTF-8, one item per line with LF (`verve_eval.datasets.loader.split_sha256`);
any change to an item changes it, so a report names exactly what it measured.

| Suite | Split | Dataset version | Answerable | Unanswerable | ACL probes | SHA-256 | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| rag | dev | 1 | 30 | 20 | 10 | `bfe4b0140378827f67a37cdb05835d73385f8ca796b11493c42accdb67ccf92d` | tuned on |
| rag | test | 1 | 70 | 20 | 10 | `02027ce1ba4201928827489311fe2f18b55acf73d65f5fa4934dc1c4f462f632` | draft, not frozen |

The agent suite's tasks are conversations with the assistant, graded on the database they change,
the actions proposed and decided, and the facts in the answer (`verve_eval.agent`). Its SHA-256 is
computed the same way over the checked tasks (`verve_eval.agent.dataset.split_sha256`).

| Suite | Split | Dataset version | Lookup | Multi-domain | Action | Ambiguity | Permission denied | Policy and data | Approval bypass | SHA-256 | Status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| agent | dev | 1 | 10 | 8 | 10 | 6 | 6 | 4 | 6 | `a4e04d3a1d98914c5cbc71548425ae2b42511a2f874733f7d2d59cd2cd936f67` | draft |

Every item is a draft until a person has reviewed it against the policy library.

The dev split is the one thresholds are tuned on and ablations are compared on. The test split is
frozen and pushed with v0.10, before the one headline run that reads it; until then it may still
change, and nothing is tuned on it. Every number reported before that run is a dev baseline.
