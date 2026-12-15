# ADR 009: Model calls are recorded once and replayed in tests, CI and the replay stack

- Status: accepted
- Date: 2026-12-13

## Context
From v0.6 Verve's answers come from hosted models on free plans (ADR 006). Calling them from tests
and CI would spend the daily allowances, put secrets into every workflow, and give a slightly
different answer on every run, so a failing check could not be told apart from a model answering
differently. A browser journey that asks a question must see the same answer every time, and the
memory gate must ingest a document and answer questions without an account.

Recording model calls and replaying them is the usual answer. Recording one file per HTTP request
is fragile here:
- embeddings go out in batches, and which texts share a batch depends on cache hits and order;
- the reranker scores a set of candidates, which shifts when one passage changes;
- requests hold dates and ids, which change on every run unless time and ids are fixed.

## Decision
- **Five modes** (`LLM_MODE`):
  - `live` calls the providers;
  - `record` sends every call to the record source and writes what comes back;
  - `replay` answers from the recordings only, and a call without one is an error;
  - `replay_or_record` replays what is recorded and records the rest;
  - `fake` answers from the fake provider (ADR 006) and uses no recording.

  `record`, `replay` and `replay_or_record` freeze the clock at the anchor date in
  `evals/anchor.yaml` and seed the ids, so every date and id a request could hold is the same on
  every run. Quota windows, breaker timers, retry waits and rate limits still read real time.
- **The record source** (`LLM_RECORD_SOURCE`) says who answers a call being recorded: `live`, the
  default, or `fake`.
  - With `fake`, the fake provider stands in for the live models under their ids, so its recordings
    sit at the digests the live ones will have. The fake embedder ignores a question's instruction
    prefix, and the fake reranker answers the logit of its score, so the live reranker's sigmoid
    gives back the lexical score.
  - `fake` is refused outside the dev and test profiles, and every recording names its source.
- **A recording is found by the SHA-256 of its canonical request**: JSON with sorted keys, no
  whitespace, UTF-8.
  - A chat call's request holds the purpose, the tier, the pinned model if any, the prompt's id and
    version with the SHA-256 of the prompt file's bytes, the messages, the tools, the response
    schema, the temperature and the longest answer allowed.
  - The model that served, the run and user ids, the deadline, the budget class and whether the
    call streamed stay out. Failover and streaming never change a digest; any edit to a prompt file
    does.
  - An embedding is recorded one text at a time: the model as vectors are stored under, the kind
    (passage or question) and the exact text sent, the question's prefix included.
  - A rerank score is recorded one pair at a time: the model, the query and the passage.

  So batching, cache hits and another set of candidates never change what is looked up.
- **Layout** (`evals/cassettes/<suite>/`):
  - `chat/<request_sha256>.json`: one file per chat call, with the canonical request
    pretty-printed for review, the response (text, streamed pieces, tool calls, finish reason,
    usage), who served it (provider, model and source) and the day it was recorded;
  - `embed.jsonl` and `rerank.jsonl`: one line per text or pair, sorted by digest, with digests of
    the texts, the vector (384 little-endian float32 values in base64) or the raw score (as Python's
    `repr` writes it, so a replay is exact), and the source. A line never holds the text.
  - `spool/<operation>.<host>.<pid>.jsonl`: the lines each recording process appends, so concurrent
    writers never collide. Chat files are written under a temporary name and renamed.

  No recording holds a header, a key, a URL, an account id or a local path. No field named `key`,
  `token` or `secret` sits next to a digest, where a secret scanner would read a credential.
- **Which recording stands for a request:**
  - a live recording is never written over;
  - live beats fake: a fake recording never replaces a live one, and a live one replaces a fake one;
  - among fake recordings the newest wins, since the fake provider computes them again and again;
  - live recordings of one request that disagree are a conflict. Lookups and `tidy` refuse them
    until all but one are deleted.
- **`verve-eval cassettes tidy --suite <suite>`** merges a suite's spools into its sorted files
  under those rules, then deletes the spools. It writes nothing when it finds a conflict.
- **A strict miss fails loudly.** In `replay`, a call without a recording raises `CassetteMiss`
  with the operation and the request's digest.
  - For a chat call it adds a unified diff, at most 40 lines, of the request against the recording
    of the same purpose and prompt that differs least.
  - For an embedding it adds the model, the kind and the first 80 characters of the text; for a
    score, the model and the first 80 characters of the query and of the passage.
  - Callers degrade when a provider is unavailable, but never on a miss: a stack replaying stale
    recordings stops instead of quietly answering from keywords.
- **Suites**, chosen with `LLM_CASSETTE_SUITE`; `corpus` is always read after the suite's own:
  - `corpus`: the vectors of the seeded policy documents' passages at the anchor date, read by every
    replayed stack;
  - `rag-dev`: the model calls of the RAG suite's dev split (questions, rewrites, rerank pairs,
    answers and the grounding check's scores);
  - `agent-dev`: the model calls of the agent suite's dev split (Vera's routing, plans, tool
    calls and answers);
  - `e2e`: the browser journeys, the uploaded policy's passages included;
  - `memory`: the memory probe's policy and questions.
- **Who replays and records:**
  - `make up-replay` starts the stack on the anchor date with `LLM_MODE=replay` and the `e2e` suite,
    with `evals/cassettes` mounted read-only (`infra/compose.cassettes.yml`). It answers the
    recorded journeys' questions with no key; a question outside the recordings fails loudly.
  - `make up-record` starts the same stack with `LLM_MODE=replay_or_record` and the folder mounted
    writable, recording from the fake provider unless `LLM_RECORD_SOURCE=live` is given. The whole
    browser suite is then run in its usual order, so a replay sees the same documents and
    candidates.
  - `make cassettes SOURCE=fake|live` records every suite in the order replay reads them, each from
    an empty database: the seed into `corpus`, the RAG dev split into `rag-dev`
    (`make eval-record SUITE=rag`), the agent dev split into `agent-dev`
    (`make eval-record SUITE=agent`), the browser suite into `e2e` and the memory probe into
    `memory`, then tidies each suite. What
    is recorded already is replayed, so it resumes; with `SOURCE=live`, a fake recording counts as
    missing and is recorded again.
  - CI: `e2e.yml` runs `make up-replay` and the browser journeys; the `memory-512m` job runs
    `make memory-probe` on the `memory` suite; the backend tests replay five `rag-dev` items and
    five `agent-dev` tasks strictly, so a prompt, corpus or graph change that was not recorded again
    fails the build. Every other test runs on the fake provider.
  - The eval runner replays `rag-dev` and `agent-dev`.
- **The committed recordings come from the fake provider until a maintainer records them live.**
  With free Workers AI and Groq accounts, the same suites are recorded again on the frozen clock.
  The digests are the same, so live recordings replace fake ones entry by entry, and a recording
  stopped by a spent allowance resumes where it stopped.
- **Eval numbers are dev baselines, kept in reports rather than in the docs.**
  - The abstention thresholds are tuned on the dev split, so its numbers track changes rather than
    measure quality. The test split is held back for one headline run in a later release.
  - A report on fake-sourced recordings says on its first line that it measures nothing about the
    models, and it stays out of the repository.
  - The dev baseline is run by a maintainer on live recordings and committed under
    `evals/reports/<run>/` with what produced it: the code tree, the split's SHA-256, the models
    that served, the recording sources, the thresholds and the anchor date.
  - The README and the changelog say how to run the suite and quote no number: a number in prose
    goes stale without notice when a prompt, the corpus or a model changes.

## Consequences
- CI and the replay stack need no key and spend no quota. A replayed call opens no connection; the
  usage ledger marks it as replayed and it counts against no provider's limits, while the daily
  budgets still count it, so a replay spends what its recording did.
- Two fresh replay runs over the same recordings give identical event streams once timestamps and
  durations are removed.
- A change to a prompt file, the corpus, the chunking or a question changes digests, so the suites
  it touches must be recorded again. The strict miss and its diff say what changed. A browser test
  that is retried may miss a recording and fail, which is intended.
- Fake-sourced recordings prove the machinery and give CI, the journeys and the memory gate
  something to replay now; the usage card and the reports name their source.
- Recordings are reviewed like code: chat files are pretty-printed and the JSONL lines are sorted,
  so a re-recording shows as a readable diff. A unit test parses every committed recording,
  recomputes its digest and checks its prompt digest against the prompt file.
- The repository grows with the recordings, about 2 KB per recorded vector. Changing the embedding
  model makes every embedding recording obsolete (ADR 006).

## Alternatives considered
- **Live calls in CI**: they spend the free allowances on every push, need secrets that workflows
  from forks cannot read, and turn a model's variation into a flaky test.
- **The fake provider everywhere**: deterministic and free, and every unit and integration test uses
  it. But the browser journeys, the memory gate and the eval suite would never see a real model's
  answer, even once live recordings exist.
- **One file per request for every operation**: batching, cache hits and candidate sets would
  change what is looked up, and one file per vector would mean thousands of files.
- **An HTTP-level recorder (such as vcrpy)**: it records below the gateway, so headers, URLs with
  the account id and authorisation ride along; a request matches only with an identical batch; and
  quotas and the usage ledger would not see a replay as one.
- **Recording on the real clock**: every request that holds a date or an id would get a new digest
  each day.
