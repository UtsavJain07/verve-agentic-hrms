# ADR 020: Evaluation gates that replay, a judge quoted only once calibrated, and telemetry that exports no text

- Status: accepted
- Date: 2026-12-25

## Context
By v0.9 Verve had five evaluation suites (policy answers, the assistant, the red team, text to SQL
and resume screening), each run by hand on its development split. Three questions were still
open:
- **Does a change make the AI worse?** A pull request that loosens the SQL validator or drops a
  row-level security policy should fail before it merges. But calling live models on every pull
  request costs free-tier requests the demo needs, needs secrets in CI, and gives different answers
  on each run.
- **Can a model grade answers?** Correctness and grounding are hard to score with rules, and an
  LLM judge is cheap. But a judge's score is only a number until someone shows that it agrees with
  a person, and a judge from the same family as the model it grades may share its blind spots.
- **How does an operator see a running Verve without leaking what it touched?** v0.9 writes
  redacted spans to files. A hosted trace viewer and metrics are what an operator actually opens,
  and both mean sending data off the machine.

## Decision
- **Gates replay; they never call a model.** On every pull request and push to `main`,
  `eval-retrieval` (retrieval metrics on the policy questions) and `eval-smoke` (agent tasks,
  answerable, unanswerable and access-control policy questions, SQL questions and malicious
  statements, resumes) run against committed recordings and `evals/thresholds.yaml`. A question
  without a recording fails as "not recorded", apart from a threshold miss, so a stale recording
  is never mistaken for a regression. Every security threshold is zero: access leaks, writes
  without approval, unauthorized writes, validator escapes and accepted fabricated quotes.
- **Planted regressions prove the gates bite.** Seven plants switch off one defence each: row-level
  security on document chunks, the approval gate, the SQL validator's ban on `pg_` functions, the
  leakage check, the tool scope filter, a tool that leaks salaries, and the check that screening
  quotes are verified. Each must be caught by its named metric on its own set of items; a run that
  misses without a metric crossing its line counts as not caught. Plants run weekly and on demand,
  and `VERVE_PLANTED` is refused outside development and test.
- **Live runs are separate, capped and resumable.** `make eval-live` pins each tier to one model
  (no failover, so the number belongs to that model), spends at most half of each model's free
  daily requests and tokens, stops when the provider's remaining-requests header says the other
  half is reached, and resumes from where it stopped with every item run exactly once. A test split
  runs only for a headline run, on a clean tree that matches the tag it names.
- **Every number carries its provenance.** A run's `summary.json` records the code tree and
  commit, the hash of each split, the model ids and pins, the judge prompt's hash and the mode.
  `make verify-report` re-derives them from git and the results file, so anyone with the repository
  can check a published number. Replayed and fake runs print a notice saying so, and the README's
  results block takes only live, verified and quotable figures.
- **The judge is quoted only once it agrees with a person.** The judge (`qwen/qwen3.8-27b`) never
  grades an answer a qwen model wrote. It returns a validated JSON verdict (correct, partial or
  incorrect; grounded or not; the unsupported sentences), repaired once, and an item it still
  cannot judge is counted as failed, never guessed. 120 answers from development splits and
  journeys are labelled by hand: 40 to tune the rubric, 80 to test it. The labelling sheet shows
  neither the verdict nor the model. Agreement is Cohen's kappa (weighted for correctness, plain
  for grounding) with a bootstrap 95% interval, and a judge-based figure is quotable only when
  kappa is at least 0.6 and the interval's lower bound at least 0.4. Until then the Quality page
  says "Not yet calibrated".
- **Telemetry exports structure, never text.** A second span processor sends OTLP/JSON over the
  existing HTTP client to Langfuse, behind v0.9's redacting exporter. It sends only AI, graph, tool
  and MCP spans of traces a run or an MCP request opens, and maps Langfuse's fields (model, token
  counts, observation type, session, environment, release) from allowlisted attributes only. A
  daily cap bounds the volume. Export is off unless all four settings are set, refused in
  evaluation processes and off in load tests. The trace id is the run's id, so the Run Inspector
  links straight to the trace.
- **Metrics come from the SDK Verve already loads.** The OpenTelemetry metrics SDK (already
  resident through the Redis client) feeds Verve's own Prometheus text renderer. `/metrics` on the
  API and a port on the worker are off by default and need a token in demo and production. Routes
  are labelled by template, and every label has a fixed set of values, so the series count stays
  bounded. Prometheus and Grafana, with three provisioned dashboards, run only in the compose
  profile `observability` (`make obs`).
- **AI work cannot starve HR work.** Copilot runs, policy answers and Ask your data use a database
  pool of their own and an in-process limit on concurrent model-backed requests. Past it a request
  waits up to two seconds, then gets 503 `ai-busy` with `Retry-After`, while leave, attendance and
  people requests keep their own pool.

## Consequences
- **Pull requests get a fast, free and repeatable signal.** The gates need no key and give the
  same answer on every run. They cannot see a model changing behaviour: the weekly model check and
  the capped live runs cover that.
- **Recordings must stay valid.** A prompt or tool change that alters a model request needs its
  recordings made again, or the gate fails as "not recorded". That is the price of determinism,
  and the failure names the item.
- **Judge-based figures wait for labels.** Until the hand labels exist and pass the agreement rule,
  every judge figure says it is not calibrated, and the README leaves it out.
- **A trace says less than a full tracer would.** Langfuse shows the shape of a run (nodes, tools,
  models, tokens and timings), never a prompt, an answer or an argument. The run's events, under
  row-level security, hold the rest.
- **Metrics on cost a little memory.** The renderer adds no package, and the measured figures with
  metrics on and off are in `docs/performance.md`.

## Alternatives considered
- **Live models in CI.** They would test the real thing, but they need secrets in CI, spend the
  demo's free requests and fail at random. Replay in CI and capped live runs by hand keep each
  honest.
- **An uncalibrated judge.** It is easy to report, but nobody can say what a 0.82 means. Kappa on
  held-out labels, with its interval, says how far the judge can be trusted.
- **The official OTLP exporter or the Langfuse SDK.** Either brings protobuf or several more
  packages into a 512 MiB process, and the SDK sends inputs and outputs unless told not to. Verve's
  exporter is a few hundred lines over a client it already has.
- **`prometheus-client`.** It is a fine library, but it would be a second metrics stack beside an
  SDK that is already loaded.
- **A separate process for AI work.** It would isolate it fully, but it doubles the memory on a
  free host. A pool and a limit inside one process give most of the isolation for almost none of
  the memory.
