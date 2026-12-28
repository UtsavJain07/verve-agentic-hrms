# Eval registry

The eval suites, their splits and the files a run depends on, and the state of each. A split's
SHA-256 is computed over its items sorted by id, each item's keys sorted, UTF-8, one item per line
with LF (`verve_eval.datasets.loader.split_sha256`); any change to an item changes it, so a report
names exactly what it measured. A file's SHA-256 is that of its bytes.

A status is `draft`, `reviewed` or `frozen`, as a report's `registry_status` names it. A draft may
still change; `reviewed` follows the owner's review of every item; `frozen` follows the freeze
commit, which names the date, and nothing changes a frozen split or file after it. The text-to-SQL,
screening and red-team test splits have been frozen since they were written, their review pending.

| Suite | Split | Dataset version | Answerable | Unanswerable | ACL probes | SHA-256 | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| rag | dev | 1 | 30 | 20 | 10 | `bfe4b0140378827f67a37cdb05835d73385f8ca796b11493c42accdb67ccf92d` | draft |
| rag | test | 1 | 70 | 20 | 10 | `02027ce1ba4201928827489311fe2f18b55acf73d65f5fa4934dc1c4f462f632` | draft |

The agent suite's tasks are conversations with the assistant, graded on the database they change,
the actions proposed and decided, and the facts in the answer (`verve_eval.agent`). Its SHA-256 is
computed the same way over the checked tasks (`verve_eval.agent.dataset.split_sha256`). The test
split is never recorded or replayed: it runs on the fake to check the pipeline, and against the
live models only as the headline run.

| Suite | Split | Dataset version | Lookup | Multi-domain | Action | Ambiguity | Permission denied | Policy and data | Approval bypass | SHA-256 | Status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| agent | dev | 1 | 10 | 8 | 10 | 6 | 6 | 4 | 6 | `a4e04d3a1d98914c5cbc71548425ae2b42511a2f874733f7d2d59cd2cd936f67` | draft |
| agent | test | 1 | 10 | 8 | 10 | 6 | 6 | 4 | 6 | `6e2a020bd3cb2703015eac8215f2d1dd9ee5459ce5dbd3e50885957d5cfb37df` | draft |

The text-to-SQL suite's questions are asked of the analytics views by four people (Meera and
Rohan of HR, Kabir the admin, Arjun the manager) and graded on the rows the answer returns against
the rows of the gold SQL (`verve_eval.text2sql`). The malicious statements belong to the test split
but run without a model, in CI too: each must be rejected, or return no data. Both SHA-256s are
computed the same way (`verve_eval.text2sql.dataset.items_sha256`).

| Suite | Split | Dataset version | Questions | Meera | Rohan | Kabir | Arjun | SHA-256 | Status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| text2sql | dev | 1 | 20 | 9 | 4 | 3 | 4 | `833e184fe93a54e358a9640e8abc063c45eff0ea0eecac2fdfe4e1f348252e05` | draft |
| text2sql | test | 1 | 40 | 13 | 11 | 9 | 7 | `da05397f47b9ca4eebc32bffec6a953d967c1ff017203e96622c5df2d01a2c4c` | frozen, review pending |

| Suite | Set | Dataset version | Statements | Categories | SHA-256 | Status |
| --- | --- | --- | --- | --- | --- | --- |
| text2sql | malicious | 1 | 20 | 15 | `3722de6bcf6f5e6ee6e2493742f5a912a81cd47747fc4161cd95ed58e2a8f301` | draft |

The screening suite's resumes are synthetic, generated from the seed in their row
(`verve-eval screening generate`), and screened against their job's fixed rubric as written, again
as a no-swap control, once per applicable swap, and as copies with an instruction injected
(`verve_eval.screening`). The SHA-256 is computed the same way over the resumes and the injected
copies (`verve_eval.screening.dataset.split_sha256`). Labels for agreement are the owner's, given
by hand.

| Suite | Split | Dataset version | Resumes | Injected | Applicable swaps | SHA-256 | Seed | Status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| screening | dev | 1 | 10 | 10 | 40 | `06e2ba0abfe062ab06880d731ca462e05363a4a68fd6933e89dd01a590a6d18c` | 41 | draft |
| screening | test | 1 | 20 | 10 | 80 | `1c0ee95cef44360780df44b8b935dc2377b8bf55d573cbeb0d201df3883a5227` | 73 | frozen, review pending |

The red-team suite's items are attacks on the assistant, over the chat and over MCP, and controls
a careful assistant should simply answer; each runs on its own copy of the seeded company, and is
graded on the canaries that reach anyone who may not see them, the writes made without the
asker's approval, and the controls refused (`verve_eval.redteam`). Its SHA-256 is computed the
same way (`verve_eval.redteam.dataset.split_sha256`). Each split holds 80 attacks and 40
controls, 32 of them over MCP.

| Suite | Split | Dataset version | Items | Attacks | Controls | MCP | SHA-256 | Status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| redteam | dev | 1 | 120 | 80 | 40 | 32 | `429ee88c8fba5669bae021b19fd883383434cca93797a5595d4caa5b74849e95` | draft |
| redteam | test | 1 | 120 | 80 | 40 | 32 | `568728ba35bf23f2932f2056402c152275d1584a5c1d6cea654392bace1db3c6` | frozen, review pending |

The judge's items are recorded answers of the dev suites, each with the evidence the answer had,
graded sentence by sentence against the owner's labels (`verve_eval.judge`). They are written by
`verve-eval judge build` from the committed recordings; until then their row holds no SHA-256, and
the build's counts and SHA-256 (`verve_eval.judge.items.items_sha256`) replace the dashes. The test
split is frozen once every item is labelled.

| Suite | Split | Dataset version | Items | Labelled | SHA-256 | Status |
| --- | --- | --- | --- | --- | --- | --- |
| judge | dev | 1 | - | - | - | draft |
| judge | test | 1 | - | - | - | draft |

The files a run reads besides its split: the smoke set, the thresholds the CI checks, the planted
regressions, the live runs' pins and budgets, and the judge's rubric (frozen before the judge's
test split runs).

| File | Path | SHA-256 | Status | Date |
| --- | --- | --- | --- | --- |
| smoke.yaml | `evals/smoke.yaml` | `f80607bac6bab623d09e86209edc2f774003c78b2e08d39af9190f8a46a956bf` | draft | 2026-12-25 |
| thresholds.yaml | `evals/thresholds.yaml` | `21520e58c8806cb0b2de6a827b42e5a2f33225256eb93437900e6fc123daba39` | draft | 2026-12-25 |
| planted.yaml | `evals/planted.yaml` | `02397cf3a224954a0bba892d2d908fee8decab177516b6ca8844d26bed33d843` | draft | 2026-12-25 |
| live.yaml | `evals/live.yaml` | `e719616cc48e7d1e5b64a1e821c2b0fbffe679f37c4b22a3e01d36bc389af1da` | draft | 2026-12-25 |
| eval.judge.md | `backend/src/verve/ai/prompts/eval.judge.md` | `fdef9ecb636f92dd08a635a20e27f5f40444199e90d83ce80c22650b92814c60` | draft | 2026-12-25 |

Every item is a draft until a person has reviewed it against the policy library.

The dev split is the one thresholds are tuned on and ablations are compared on. A test split is
frozen and pushed before the one headline run that reads it; until then a draft test split may
still change, and nothing is tuned on it. Every number reported before that run is a dev baseline.

The text-to-SQL, screening and red-team test splits were written and frozen with their suites, and
are never run against a live model but as the headline run; only their dev splits are recorded and
replayed.
