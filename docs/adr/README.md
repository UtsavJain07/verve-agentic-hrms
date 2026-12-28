# Architecture decision records

Each record explains one decision: the context, what was decided, its consequences and the
alternatives considered. A record is added in the release where its decision first becomes code,
and a later decision supersedes a record rather than rewriting it.

| ADR | Decision | Status |
|---|---|---|
| [001](001-modular-monolith.md) | A modular monolith | accepted |
| [002](002-postgres-for-everything.md) | PostgreSQL for data, vectors, search, jobs, checkpoints and audit | accepted |
| [003](003-row-level-security.md) | Row-level security as defence in depth | accepted |
| [004](004-graph-runtime-and-gateway.md) | The copilot's graph runs on LangGraph; model calls stay in Verve's gateway | accepted |
| [005](005-ai-writes-need-approval.md) | Every change the assistant makes waits for the asker's approval | accepted |
| [006](006-embeddings-and-reranking-through-workers-ai.md) | Embeddings and reranking through Workers AI's free API | accepted |
| [007](007-mcp-server-with-personal-access-tokens.md) | An MCP server in the API, with personal access tokens; changes wait for the person | accepted |
| [008](008-bff-session-cookies.md) | A backend-for-frontend with httpOnly session cookies | accepted |
| [009](009-record-and-replay.md) | Record and replay of model calls | accepted |
| [010](010-nextjs-and-typescript.md) | Next.js with TypeScript, with a backend-for-frontend | accepted |
| [011](011-jobs-and-transactional-outbox.md) | A PostgreSQL job queue and a transactional outbox | accepted |
| [012](012-deterministic-engines.md) | Deterministic engines compute; the language model only explains | accepted |
| [013](013-uuidv7-keys.md) | UUIDv7 primary keys, assigned by the application | accepted |
| [014](014-server-sent-events.md) | Server-sent events for realtime updates | accepted |
| [015](015-single-tenant.md) | One company per deployment | accepted |
| [016](016-uploaded-files.md) | Uploaded files: checked by content, kept in PostgreSQL, parsed in a separate process | accepted |
| [017](017-text-to-sql-read-only-views.md) | Text-to-SQL runs as a read-only role over security-barrier views, behind an allowlist | accepted |
| [018](018-screening-scores-verified-evidence.md) | AI screening scores only verified evidence, ranks and never rejects; the fairness audit is a floor, not proof | accepted |
| [019](019-guardrails-tracing-red-team.md) | Guardrails that log decisions not text, tracing that redacts at two points, and a red team with canaries | accepted |
| [020](020-evaluation-gates-judge-telemetry.md) | Evaluation gates that replay, a judge quoted only once calibrated, and telemetry that exports no text | accepted |

Numbers are reserved for decisions recorded in later releases, so the gaps are intentional.
