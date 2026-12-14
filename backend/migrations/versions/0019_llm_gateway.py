"""The AI gateway's usage log.

`ai.llm_calls` holds one insert-only row for every call to a model, replayed and fake ones
included: what it was for, the tier and the model that served it, the mode and what it did with
the recordings, the prompt's id, version and digest, the budget class, the tokens (and, for
embedding and reranking, the texts and neurons), the latency, the retries and failover, and the
outcome. No prompt or answer text is stored, only digests and counts. The usage card and the
daily budgets read it by day and model and by day and user.

Row-level security: HR, admins and the system read it; only the system writes it (the gateway
writes each row in its own system transaction, never in the caller's) and deletes it (the prune
of old rows); nobody updates a row.

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-12
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0019"
down_revision: str | Sequence[str] | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "ai.llm_calls"
OPERATIONS = ("chat", "stream", "structured", "embed", "rerank")
# Every purpose of a call, those of later versions included, so they need no migration here.
PURPOSES = (
    "answer",
    "rewrite",
    "ingest",
    "retrieve",
    "ground",
    "route",
    "plan",
    "specialist",
    "synthesize",
    "verify",
    "sql",
    "parse",
    "screen",
    "judge",
    "guard",
    "safety",
)
TIERS = ("fast", "strong", "guard", "safety", "judge", "embed", "rerank")
PROVIDERS = ("groq", "workers_ai", "fake")
MODES = ("live", "record", "replay", "replay_or_record", "fake")
CASSETTE_USES = ("none", "hit", "recorded")
SOURCES = ("live", "fake")
BUDGET_CLASSES = ("interactive", "background", "eval")
STATUSES = ("ok", "error")
ERROR_CLASSES = (
    "quota_exhausted",
    "budget_exceeded",
    "provider_unavailable",
    "rate_limited",
    "server_error",
    "timeout",
    "invalid_output",
    "cassette_miss",
    "cancelled",
    "deadline",
)
MODEL_ID_MAX = 100
INDEXES = (("quota_day", "model"), ("quota_day", "user_id"), ("created_at",), ("run_id",))

# The context helpers, as in the earlier revisions: a revision is a frozen copy, so they are
# repeated here rather than imported.
ROLE = "(SELECT app.current_app_role())"


def role_in(*roles: str) -> str:
    """Return the condition "the context's role is one of `roles`"."""
    names = ", ".join(f"'{role}'" for role in roles)
    return f"{ROLE} IN ({names})"


SYSTEM = role_in("system")
# (command, condition). Rows are never updated: UPDATE is revoked instead of given a policy.
POLICIES: tuple[tuple[str, str], ...] = (
    ("SELECT", role_in("hr", "admin", "system")),
    ("INSERT", SYSTEM),
    ("DELETE", SYSTEM),
)


def upgrade() -> None:
    """Create the usage log, its indexes and its policies."""
    create_llm_calls()
    for columns in INDEXES:
        op.execute(
            f"CREATE INDEX ix_llm_calls_{'_'.join(columns)} ON {TABLE} ({', '.join(columns)})"
        )
    op.execute(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY")
    for command, condition in POLICIES:
        op.execute(create_policy(command, condition))
    op.execute(f"REVOKE UPDATE ON {TABLE} FROM verve_app")


def downgrade() -> None:
    """Drop the usage log; its rows go with it."""
    op.execute(f"DROP TABLE {TABLE}")


def create_llm_calls() -> None:
    """Create `ai.llm_calls`."""
    op.execute(
        f"""
        CREATE TABLE {TABLE} (
            id uuid NOT NULL DEFAULT uuidv7(),
            created_at timestamptz NOT NULL,
            quota_day date NOT NULL,
            operation text NOT NULL,
            purpose text NOT NULL,
            tier text,
            provider text,
            model text,
            mode text NOT NULL,
            cassette text NOT NULL,
            source text,
            prompt_id text,
            prompt_version smallint,
            prompt_sha256 char(64),
            budget_class text NOT NULL,
            tokens_in integer NOT NULL,
            tokens_out integer NOT NULL,
            items smallint,
            neurons numeric(10, 3),
            latency_ms integer NOT NULL,
            first_token_ms integer,
            retries smallint NOT NULL,
            failover_from text,
            status text NOT NULL,
            error_class text,
            request_sha256 char(64),
            run_id uuid,
            user_id uuid,
            cost_equivalent_usd numeric(12, 6),
            CONSTRAINT pk_llm_calls PRIMARY KEY (id),
            CONSTRAINT fk_llm_calls_user_id_users FOREIGN KEY (user_id) REFERENCES app.users (id),
            CONSTRAINT ck_llm_calls_operation CHECK (operation IN ({quoted(OPERATIONS)})),
            CONSTRAINT ck_llm_calls_purpose CHECK (purpose IN ({quoted(PURPOSES)})),
            CONSTRAINT ck_llm_calls_tier CHECK (tier IN ({quoted(TIERS)})),
            CONSTRAINT ck_llm_calls_provider CHECK (provider IN ({quoted(PROVIDERS)})),
            CONSTRAINT ck_llm_calls_model CHECK (char_length(model) BETWEEN 1 AND {MODEL_ID_MAX}),
            CONSTRAINT ck_llm_calls_mode CHECK (mode IN ({quoted(MODES)})),
            CONSTRAINT ck_llm_calls_cassette CHECK (cassette IN ({quoted(CASSETTE_USES)})),
            CONSTRAINT ck_llm_calls_source CHECK (source IN ({quoted(SOURCES)})),
            CONSTRAINT ck_llm_calls_prompt_id
                CHECK (char_length(prompt_id) BETWEEN 1 AND {MODEL_ID_MAX}),
            CONSTRAINT ck_llm_calls_prompt_version CHECK (prompt_version >= 1),
            CONSTRAINT ck_llm_calls_prompt_sha256 CHECK (prompt_sha256 ~ '^[0-9a-f]{{64}}$'),
            -- A chat call names its prompt whole; embedding and reranking name none.
            CONSTRAINT ck_llm_calls_prompt CHECK (
                (prompt_id IS NULL) = (prompt_version IS NULL)
                AND (prompt_id IS NULL) = (prompt_sha256 IS NULL)
            ),
            CONSTRAINT ck_llm_calls_budget_class
                CHECK (budget_class IN ({quoted(BUDGET_CLASSES)})),
            CONSTRAINT ck_llm_calls_tokens_in CHECK (tokens_in >= 0),
            CONSTRAINT ck_llm_calls_tokens_out CHECK (tokens_out >= 0),
            CONSTRAINT ck_llm_calls_items CHECK (items >= 0),
            CONSTRAINT ck_llm_calls_neurons CHECK (neurons >= 0),
            -- Only Workers AI counts neurons, and only for embedding and reranking.
            CONSTRAINT ck_llm_calls_neurons_operation
                CHECK (neurons IS NULL OR operation IN ('embed', 'rerank')),
            CONSTRAINT ck_llm_calls_latency_ms CHECK (latency_ms >= 0),
            CONSTRAINT ck_llm_calls_first_token_ms CHECK (first_token_ms >= 0),
            CONSTRAINT ck_llm_calls_retries CHECK (retries >= 0),
            CONSTRAINT ck_llm_calls_failover_from
                CHECK (char_length(failover_from) BETWEEN 1 AND {MODEL_ID_MAX}),
            CONSTRAINT ck_llm_calls_status CHECK (status IN ({quoted(STATUSES)})),
            CONSTRAINT ck_llm_calls_error_class CHECK (error_class IN ({quoted(ERROR_CLASSES)})),
            -- A failed call says why; a successful one has no error.
            CONSTRAINT ck_llm_calls_status_error_class
                CHECK ((status = 'error') = (error_class IS NOT NULL)),
            CONSTRAINT ck_llm_calls_request_sha256
                CHECK (request_sha256 ~ '^[0-9a-f]{{64}}$'),
            CONSTRAINT ck_llm_calls_cost_equivalent_usd CHECK (cost_equivalent_usd >= 0)
        )
        """
    )


def create_policy(command: str, condition: str) -> str:
    """Return the CREATE POLICY statement for one cell of the access table."""
    clause = "WITH CHECK" if command == "INSERT" else "USING"
    return (
        f"CREATE POLICY llm_calls_{command.lower()} ON {TABLE} "
        f"FOR {command} TO verve_app {clause} ({condition})"
    )


def quoted(values: Sequence[str]) -> str:
    """Return the values as a list of SQL string literals."""
    return ", ".join(f"'{value}'" for value in values)
