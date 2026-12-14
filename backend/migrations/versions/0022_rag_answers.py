"""Stored answers to questions about the policies.

`ai.rag_answers` keeps one row per question asked: the question (and how the conversation
rewrote it), how the passages were found and what each stage made of them, the numbered sources,
the sentences shown with their citations, how every sentence of the model's answer was checked,
whether the question got the abstention and against which threshold, what did not work as usual,
the model and prompt that wrote it, the tokens and times, and the asker's feedback. CHECKs keep
the abstention, the threshold, the prompt and the feedback columns in step.

Row-level security, one policy per cell as in the earlier revisions: the asker and the system
read and write a row; nobody reads another person's questions, HR and admins included. The asker
may then change only the four feedback columns (the table's UPDATE privilege is revoked and given
back on those columns, as for a notification's read marker), and nobody deletes an answer.

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-12
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0022"
down_revision: str | Sequence[str] | None = "0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RETRIEVAL_MODES = ("hybrid_reranked", "hybrid_fused", "keyword_reranked", "keyword_only", "none")
ABSTAIN_REASONS = ("low_score", "no_results", "not_covered")
THRESHOLD_SOURCES = ("provisional", "fake", "calibrated")
DEGRADATIONS = (
    "embeddings_unavailable",
    "reranker_unavailable",
    "llm_unavailable",
    "quota_exhausted",
    "budget_exceeded",
    "grounding_lexical",
)
FEEDBACK_REASONS = ("wrong", "incomplete", "not_cited", "outdated", "other")
FEEDBACK_COLUMNS = ("feedback_helpful", "feedback_reason", "feedback_note", "feedback_at")
QUESTION_MIN = 3
QUESTION_MAX = 500
ANSWER_MAX = 4000
RETRIEVED_MAX = 30
SOURCES_MAX = 5
MODEL_ID_MAX = 100
FEEDBACK_NOTE_MAX = 500

# The context helpers, as in the earlier revisions: a revision is a frozen copy, so they are
# repeated here rather than imported.
UID = "(SELECT app.current_user_id())"
ROLE = "(SELECT app.current_app_role())"


def role_in(*roles: str) -> str:
    """Return the condition "the context's role is one of `roles`"."""
    names = ", ".join(f"'{role}'" for role in roles)
    return f"{ROLE} IN ({names})"


SYSTEM = role_in("system")
OWN_ROWS = f"user_id = {UID} OR {SYSTEM}"

# (table, command, condition). For UPDATE the condition is both USING and WITH CHECK. There is
# no DELETE policy: the privilege is revoked.
POLICIES: tuple[tuple[str, str, str], ...] = (
    ("ai.rag_answers", "SELECT", OWN_ROWS),
    ("ai.rag_answers", "INSERT", OWN_ROWS),
    # Feedback is the asker's own word; the system never changes an answer once stored.
    ("ai.rag_answers", "UPDATE", f"user_id = {UID}"),
)


def upgrade() -> None:
    """Create the answers, their policies, and the narrowed privileges."""
    create_rag_answers()
    op.execute("ALTER TABLE ai.rag_answers ENABLE ROW LEVEL SECURITY")
    for table, command, condition in POLICIES:
        op.execute(create_policy(table, command, condition))
    op.execute("REVOKE UPDATE, DELETE ON ai.rag_answers FROM verve_app")
    op.execute(f"GRANT UPDATE ({', '.join(FEEDBACK_COLUMNS)}) ON ai.rag_answers TO verve_app")


def downgrade() -> None:
    """Drop the answers; their policies and privileges go with them."""
    op.execute("DROP TABLE ai.rag_answers")


def create_rag_answers() -> None:
    """Create the answers and the indexes that read them by asker and by date."""
    op.execute(
        f"""
        CREATE TABLE ai.rag_answers (
            id uuid NOT NULL DEFAULT uuidv7(),
            created_at timestamptz NOT NULL,
            user_id uuid NOT NULL,
            run_id uuid,
            question text NOT NULL,
            rewritten_question text,
            history_used boolean NOT NULL DEFAULT false,
            document_id uuid,
            retrieval_mode text NOT NULL,
            retrieved jsonb NOT NULL,
            sources jsonb NOT NULL,
            answer text NOT NULL,
            citations jsonb NOT NULL,
            grounding jsonb NOT NULL,
            withheld smallint NOT NULL DEFAULT 0,
            abstained boolean NOT NULL,
            abstain_reason text,
            top_score double precision,
            threshold double precision,
            threshold_source text,
            degraded text[] NOT NULL DEFAULT '{{}}',
            model text,
            prompt_id text,
            prompt_version smallint,
            prompt_sha256 char(64),
            tokens_in integer NOT NULL DEFAULT 0,
            tokens_out integer NOT NULL DEFAULT 0,
            latency_ms integer NOT NULL,
            first_sentence_ms integer,
            feedback_helpful boolean,
            feedback_reason text,
            feedback_note text,
            feedback_at timestamptz,
            CONSTRAINT pk_rag_answers PRIMARY KEY (id),
            CONSTRAINT fk_rag_answers_user_id_users
                FOREIGN KEY (user_id) REFERENCES app.users (id),
            CONSTRAINT ck_rag_answers_question
                CHECK (char_length(question) BETWEEN {QUESTION_MIN} AND {QUESTION_MAX}),
            CONSTRAINT ck_rag_answers_rewritten_question
                CHECK (char_length(rewritten_question) BETWEEN 1 AND {QUESTION_MAX}),
            -- A question is rewritten only from the conversation's earlier turns.
            CONSTRAINT ck_rag_answers_rewritten_from_history
                CHECK (rewritten_question IS NULL OR history_used),
            CONSTRAINT ck_rag_answers_retrieval_mode
                CHECK (retrieval_mode IN ({quoted(RETRIEVAL_MODES)})),
            CONSTRAINT ck_rag_answers_retrieved
                CHECK (jsonb_typeof(retrieved) = 'array'
                    AND jsonb_array_length(retrieved) <= {RETRIEVED_MAX}),
            CONSTRAINT ck_rag_answers_sources
                CHECK (jsonb_typeof(sources) = 'array'
                    AND jsonb_array_length(sources) <= {SOURCES_MAX}),
            CONSTRAINT ck_rag_answers_answer CHECK (char_length(answer) <= {ANSWER_MAX}),
            CONSTRAINT ck_rag_answers_citations CHECK (jsonb_typeof(citations) = 'array'),
            CONSTRAINT ck_rag_answers_grounding CHECK (jsonb_typeof(grounding) = 'array'),
            CONSTRAINT ck_rag_answers_withheld CHECK (withheld >= 0),
            CONSTRAINT ck_rag_answers_abstain_reason
                CHECK (abstain_reason IN ({quoted(ABSTAIN_REASONS)})),
            -- An abstention always says why, and only an abstention does.
            CONSTRAINT ck_rag_answers_abstained
                CHECK (abstained = (abstain_reason IS NOT NULL)),
            CONSTRAINT ck_rag_answers_threshold_source
                CHECK (threshold_source IN ({quoted(THRESHOLD_SOURCES)})),
            -- A threshold always says where it comes from.
            CONSTRAINT ck_rag_answers_threshold
                CHECK ((threshold IS NULL) = (threshold_source IS NULL)),
            CONSTRAINT ck_rag_answers_degraded
                CHECK (degraded <@ ARRAY[{quoted(DEGRADATIONS)}]::text[]),
            CONSTRAINT ck_rag_answers_model
                CHECK (char_length(model) BETWEEN 1 AND {MODEL_ID_MAX}),
            CONSTRAINT ck_rag_answers_prompt_id
                CHECK (char_length(prompt_id) BETWEEN 1 AND {MODEL_ID_MAX}),
            CONSTRAINT ck_rag_answers_prompt_version CHECK (prompt_version >= 1),
            CONSTRAINT ck_rag_answers_prompt_sha256 CHECK (prompt_sha256 ~ '^[0-9a-f]{{64}}$'),
            -- The prompt is recorded whole or not at all.
            CONSTRAINT ck_rag_answers_prompt
                CHECK ((prompt_id IS NULL) = (prompt_version IS NULL)
                    AND (prompt_id IS NULL) = (prompt_sha256 IS NULL)),
            CONSTRAINT ck_rag_answers_tokens CHECK (tokens_in >= 0 AND tokens_out >= 0),
            CONSTRAINT ck_rag_answers_latency_ms CHECK (latency_ms >= 0),
            CONSTRAINT ck_rag_answers_first_sentence_ms CHECK (first_sentence_ms >= 0),
            CONSTRAINT ck_rag_answers_feedback_reason_value
                CHECK (feedback_reason IN ({quoted(FEEDBACK_REASONS)})),
            CONSTRAINT ck_rag_answers_feedback_note
                CHECK (char_length(feedback_note) <= {FEEDBACK_NOTE_MAX}),
            -- Feedback records when it was given; a reason or a note comes only with it, and
            -- a reason only when the answer did not help.
            CONSTRAINT ck_rag_answers_feedback_at
                CHECK ((feedback_helpful IS NULL) = (feedback_at IS NULL)),
            CONSTRAINT ck_rag_answers_feedback_reason
                CHECK (feedback_reason IS NULL OR feedback_helpful = false),
            CONSTRAINT ck_rag_answers_feedback_note_with_feedback
                CHECK (feedback_note IS NULL OR feedback_helpful IS NOT NULL)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_rag_answers_user_id_created_at ON ai.rag_answers (user_id, created_at)"
    )
    op.execute("CREATE INDEX ix_rag_answers_created_at ON ai.rag_answers (created_at)")


# The SQL below is built from this file's constants only.


def policy_name(table: str, command: str) -> str:
    """Return the policy's name, such as `rag_answers_select`."""
    return f"{table.split('.')[1]}_{command.lower()}"


def create_policy(table: str, command: str, condition: str) -> str:
    """Return the CREATE POLICY statement for one cell of the access table."""
    clauses = {
        "SELECT": f"USING ({condition})",
        "DELETE": f"USING ({condition})",
        "INSERT": f"WITH CHECK ({condition})",
        "UPDATE": f"USING ({condition}) WITH CHECK ({condition})",
    }
    return (
        f"CREATE POLICY {policy_name(table, command)} ON {table} "
        f"FOR {command} TO verve_app {clauses[command]}"
    )


def quoted(values: Sequence[str]) -> str:
    """Return the values as a list of SQL string literals."""
    return ", ".join(f"'{value}'" for value in values)
