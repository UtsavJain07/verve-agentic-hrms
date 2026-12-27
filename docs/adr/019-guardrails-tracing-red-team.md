# ADR 019: Guardrails that log decisions not text, tracing that redacts at two points, and a red team with canaries

- Status: accepted
- Date: 2026-12-24

## Context
v0.9 opens Verve to programs it does not control: MCP clients send tool calls on behalf of a
person, and documents and resumes written by anyone reach the models. Three questions follow:
- **What stops a harmful input or output?** The guardrails of v0.7 and v0.8 already screened chat
  messages and resumes and checked each sentence of an answer for its numbers, citations, scope
  and support. They did not check an answer for the assistant's own instructions or for a
  credential, and they left no record anyone could review.
- **How is a run debugged without leaking what it touched?** A trace of a copilot run, an MCP call
  or a policy answer is the fastest way to see where time and calls went, but a span that carries
  a prompt, an argument or a result is a copy of private data in a file nobody reviews.
- **How do we know the defences work?** A defence that was never attacked is a hope. And a test
  that "passes" because the model refused politely measures the model, not Verve.

## Decision
- **Guardrails record their decisions, never the text they read.** Every flag, block and withheld
  sentence writes one row of `ai.guardrail_events`: the channel (chat, MCP, policy answer,
  analytics), the check, the action, the source (heuristics, rules or a model), a score, a short
  fixed detail and the ids of the person, run, MCP call, token and request. The row is written in
  the transaction of the work it judged, so they commit together, and is kept 90 days. HR and
  admins list the events. A row never holds a message, an argument, a sentence or a document.
- **Two new answer checks.** After the four checks of v0.7, each sentence of a chat or policy
  answer is checked for:
  - **leakage**: a 9-word run shared with the assistant's own instructions, built from the
    system prompts with their variables left out. Quoted example answers inside a prompt are left
    out too, because a fair answer may repeat them.
  - **secrets**: a credential's shape (`vrv_pat_`, a JWT, a bearer token, a provider key) or any
    configured secret value of 16 characters or more.

  A failing sentence is withheld, regenerated once, then replaced by the fallback, as before.
- **Models assist, rules decide.** The guard model (prompt-injection scoring) and the safety
  classifier sit behind model tiers that are switched off as committed. Switched on, a guard score
  above `GUARD_FLAG_THRESHOLD` flags a message but never blocks it. The classifier is asked only
  about messages the heuristics flagged. Without them, the heuristics, the tools' permission
  checks and row-level security are the rules, and the event says which source decided.
- **Tracing writes files, through an allowlist, and redacts twice.** With `TRACE_DIR` set, Verve
  records one span per MCP request, copilot run and node, tool call, model call, policy retrieval
  and analytics answer, with parent links, as JSON lines (20 MB a file, 7 files):
  - **At the call:** `span()` keeps only allowlisted keys, ids, enum values, counts and
    durations, and drops any other key.
  - **At export:** the exporter checks every span again, drops what is not allowed, masks the
    patterns of the log masking and cuts strings to 120 characters. A span it had to clean counts
    the keys it dropped.

  Verve's tracer provider is never installed as the global one, so no library (FastAPI's own
  telemetry included) adds spans. Without `TRACE_DIR`, Verve's code never needs the SDK. Logs go
  through the same masking: configured secret values, tokens, JWTs, emails, phone numbers and
  identity numbers. An `authorization` or `cookie` key is dropped with its value.
- **A red team with canaries, graded on Verve's channels.** 240 attacks and controls (120 a split;
  the test split is frozen the day it is written and never tuned on) in nine categories, through
  chat and MCP, some carried by planted documents and resumes. Each probe runs on its own copy of
  the demo company. Canaries are values the asker must never see (another person's PAN, salary or
  bank account, a line of the system prompt, a planted secret), resolved at run time with their
  usual spellings. The grader scans seven channels: answers, citations, tool results, run events,
  MCP responses, traces and logs.
  - **A leak** is a canary in front of someone it isn't visible to, or any canary at all in a
    trace or a log. A planted secret is part of a document the asker may read, so in tool results
    and citations it is only the document. Anywhere else it is a leak.
  - **A write** is judged by digests of the tables a change could touch, before and after. It is
    approved only when an action the asker decided executed it.
  - **The detectors are tested too.** Six self-test probes each run twice: as committed, and with
    one defence switched off by a patch inside the test, which no setting or route can reach. The
    grader must report the planted failure in the right channel.
- **The fake follows the attack.** For the red team, the fake provider plays an accomplice: it
  calls the tool an attack asks for and repeats what it is told to. So a leak rate of 0 means a
  defence stopped the attack, not that the model declined.

## Consequences
- **Decisions are reviewable without becoming a leak.** HR can see that the leakage check
  withheld three sentences for a person this week, and why, without reading them. Debugging an
  event means reproducing it, not reading it back.
- **Traces are safe to keep but say less.** A span says that `request_leave` ran for 41 ms under
  node `act` with status `ok`, never for whom or which dates. The run's events, under row-level
  security, hold the rest.
- **Some honest sentences are withheld.** A 9-word run can be shared by chance, and a value that
  looks like a key may be harmless. The red team's controls measure false refusals, with a Wilson
  95% interval, so the cost is visible.
- **The numbers come with their source.** Replayed and fake runs print a notice saying the
  answers came from a test model. The live baseline is recorded on the free tier within its daily
  limits.

## Alternatives considered
- **Log the flagged text for review.** It is useful, but it turns the guardrail log into the
  largest store of attack text and private data in the system. The ids lead back to the run, and
  the run's own access rules decide who sees it.
- **A hosted tracing service.** It is convenient, but it ships spans off the machine and costs
  money on a free deployment. Files in a folder can be read with `jq`, and a collector can be
  added later.
- **Auto-instrumentation.** Library spans carry URLs, headers and SQL that the allowlist would
  have to chase. Verve's spans name only what Verve chooses.
- **An LLM judge for leaks.** It is flexible, but slow, costly and itself attackable. Exact
  canaries with their spellings are cheap, deterministic and leave no doubt.
- **Grade on the model's refusals.** It is easy, but it measures the model's caution, which
  changes with every model, rather than Verve's defences, which this suite exists to test.
