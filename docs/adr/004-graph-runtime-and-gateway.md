# ADR 004: The copilot's graph runs on LangGraph; model calls stay in Verve's gateway

- Status: accepted
- Date: 2026-12-13

## Context
From v0.7, Vera answers questions that cross modules and prepares changes for people to approve.
One request can mean several steps:
- route the question;
- plan up to three independent tasks and run them in parallel;
- call tools under the asker's permissions;
- write an answer whose numbers and citations are checked sentence by sentence;
- stop for an approval that may come hours later;
- carry out what was approved.

That work has to survive the API process restarting at any point, without doing a step's
side effects twice. It also has to be inspectable afterwards: which nodes ran, with which model,
what each tool returned, and a replay from any step.

Every model call already goes through Verve's gateway (ADR 006, ADR 009). The gateway picks the
tier, keeps the daily budgets and per-model quotas, falls back across models, records and
replays calls, and answers from the fake provider when there are no keys. The copilot must not
open a second path to the models.

## Decision
- **A LangGraph `StateGraph`** (LangGraph 1.3) holds the copilot's nodes and edges:
  - `load_context` and `guard_in` first;
  - then `route`, which leads to a direct answer, one specialist, the knowledge search, or a plan;
  - a plan fans out up to three tasks with `Send`;
  - after the tasks, `synthesize` and `verify`;
  - for a write: `stage_proposals`, `approval_gate` (an `interrupt`), `execute` and `confirm`.

  Only `approval_gate` leads to `execute` (ADR 005). Parallel tasks run three at a time live, and
  one at a time when the clock is frozen, so recordings replay in a fixed order.
- **Checkpoints in PostgreSQL** (ADR 002), written by `langgraph-checkpoint-postgres`'s saver:
  - they live in a `langgraph` schema of the same database, keyed by the run's id;
  - a checkpoint is written after every node and every parallel task, before the next one starts;
  - a restarted run resumes from its last checkpoint, and finished parallel tasks are not run
    again;
  - the saver has its own small connection pool;
  - the application role may only read and write its four tables;
  - a run's checkpoints are deleted with its conversation.
- **One seam.** Nodes and the graph state import nothing from LangGraph. A `GraphRuntime`
  protocol (`start`, `resume`, `history`, `fork`) is the only boundary, implemented once in
  `ai/copilot/runtime/langgraph.py`. The state is a Pydantic model kept as JSON and never
  pickled; the model never sees an id from it. The prebuilt agents are not used: the specialist's
  tool loop is Verve's own code, at most three rounds.
- **Models through the gateway only.** Nodes call `Gateway` for structured routing and plans,
  tool-calling completions and streamed answers. LangChain's model classes are not used. Tools
  come from Verve's own registry, bound to the asker's permissions. Requests and recordings use
  Groq's chat-completions shape for tool calls.
- **No tracing service.** The API refuses to start when `LANGSMITH_TRACING` or
  `LANGCHAIN_TRACING_V2` (or their older spellings) is set to a true value. A test checks that a run opens no connection
  except to the gateway's providers and the database. Each run's own events and checkpoints are
  the trace, and the Run Inspector shows them.
- **Runs belong to Verve:**
  - runs, events and leases are in Verve's own tables (`ai.agent_runs`, `ai.agent_events`), and a
    supervisor in the API process claims queued runs;
  - while a run is in flight, its lease is renewed every 10 seconds and extends 30 seconds ahead,
    and recovery picks up any run whose lease has expired;
  - every event is stored with a sequence number before it is streamed, so a browser that
    reconnects resumes exactly (ADR 014).

## Consequences
- **Durability comes from the checkpointer**, not from code of Verve's own. The price is about two
  dozen more packages in the API image and a schema whose tables have no row-level security. Only
  the runtime's store opens that schema, and the Inspector reads a run's checkpoints only after
  row-level security has shown the run to the reader.
- **A step may run more than once.** A node that was running when the process died runs again
  from its start, so every node is safe to repeat. `approval_gate` has no side effect, and
  `execute` relies on the action's status and the domain row's unique reference (ADR 005).
- **The gateway's guarantees cover the copilot unchanged:**
  - budgets per run and per day;
  - quotas, and the choice among fast models by remaining headroom;
  - record and replay, so the agent suite and the browser journeys run without keys.
- **The runtime can be replaced.** Replacing it touches the protocol's one implementation and
  one migration, not the nodes.

## Alternatives considered
- **A runtime of Verve's own** (supersteps, a checkpoint table and interrupts in about 500
  lines): no new dependency. It would re-implement parallel fan-out, interrupts, resume and
  checkpoint history, which LangGraph already provides and many projects already run.
- **A prebuilt ReAct agent with LangChain model classes**: less code. But it hides the tool loop,
  and its model calls would bypass the gateway's budgets, quotas, recordings and fake provider.
- **A hosted agent platform**: another account with its own limits and costs, and conversations
  about people's leave and pay would leave the stack.
