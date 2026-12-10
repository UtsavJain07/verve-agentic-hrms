"""Audit: an append-only log whose rows are chained by SHA-256 hashes when they commit.

Rows are inserted with `chain_seq`, `prev_hash` and `hash` empty. At commit, a deferred
constraint trigger takes an advisory lock (so commits chain one at a time), reads the current
head of the chain and gives the row the next `chain_seq`, the head's hash as `prev_hash`, and
`hash = sha256(prev_hash || canonical row)`. Editing or deleting any chained row breaks the chain
from that row on, which `/audit/verify` detects by recomputing it.

The trigger function is the only SECURITY DEFINER function: it runs as the owner, because the
app role may only insert and read audit rows, never update them. Writers run at READ COMMITTED
(the default), so each commit sees the head the previous commit left.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-10
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0004"
down_revision: str | Sequence[str] | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The columns the app writes; the chain columns and `seq` are the database's.
APP_COLUMNS = (
    "at, actor_user_id, channel, action, entity_type, entity_id, before, after, request_id, run_id"
)

# Every column except the chain's own, as JSON. jsonb orders keys canonically, and the instant
# is rendered in UTC, so the text never depends on session settings such as TimeZone.
CANONICAL = """
CREATE FUNCTION audit.canonical(r audit.audit_log) RETURNS text
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog, audit
AS $$
    SELECT jsonb_build_object(
        'seq', r.seq,
        'at', r.at AT TIME ZONE 'UTC',
        'actor_user_id', r.actor_user_id,
        'channel', r.channel,
        'action', r.action,
        'entity_type', r.entity_type,
        'entity_id', r.entity_id,
        'before', r.before,
        'after', r.after,
        'request_id', r.request_id,
        'run_id', r.run_id
    )::text
$$
"""

CHAIN_ROW = """
CREATE FUNCTION audit.chain_row() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, audit
AS $$
DECLARE
    head_seq bigint;
    head_hash bytea;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended('verve.audit_chain', 0));
    SELECT chain_seq, hash INTO head_seq, head_hash
    FROM audit.audit_log
    WHERE chain_seq IS NOT NULL
    ORDER BY chain_seq DESC
    LIMIT 1;
    IF head_seq IS NULL THEN
        head_seq := 0;
        -- The genesis row links to 32 zero bytes.
        head_hash := decode(repeat('00', 32), 'hex');
    END IF;
    UPDATE audit.audit_log AS a
    SET chain_seq = head_seq + 1,
        prev_hash = head_hash,
        hash = sha256(head_hash || convert_to(audit.canonical(a), 'UTF8'))
    WHERE a.seq = NEW.seq;
    RETURN NULL;
END
$$
"""


def upgrade() -> None:
    """Create the audit log, its canonical form and the chaining trigger."""
    op.execute(
        """
        CREATE TABLE audit.audit_log (
            seq bigint GENERATED ALWAYS AS IDENTITY,
            chain_seq bigint,
            at timestamptz NOT NULL,
            actor_user_id uuid,
            channel text NOT NULL,
            action text NOT NULL,
            entity_type text NOT NULL,
            entity_id uuid,
            before jsonb,
            after jsonb,
            request_id text,
            run_id uuid,
            prev_hash bytea,
            hash bytea,
            CONSTRAINT pk_audit_log PRIMARY KEY (seq),
            CONSTRAINT uq_audit_log_chain_seq UNIQUE (chain_seq),
            CONSTRAINT ck_audit_log_channel CHECK (channel IN ('ui', 'agent', 'mcp', 'system'))
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_audit_log_entity_type_entity_id "
        "ON audit.audit_log (entity_type, entity_id)"
    )
    op.execute("CREATE INDEX ix_audit_log_at ON audit.audit_log (at)")
    # The app may insert only the columns it owns; the chain columns are the trigger's.
    op.execute("REVOKE INSERT ON audit.audit_log FROM verve_app")
    op.execute(f"GRANT INSERT ({APP_COLUMNS}) ON audit.audit_log TO verve_app")
    op.execute(CANONICAL)
    op.execute(CHAIN_ROW)
    op.execute("REVOKE ALL ON FUNCTION audit.chain_row() FROM PUBLIC")
    op.execute(
        "CREATE CONSTRAINT TRIGGER audit_chain AFTER INSERT ON audit.audit_log "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION audit.chain_row()"
    )


def downgrade() -> None:
    """Drop the trigger, its functions and the audit log."""
    op.execute("DROP TRIGGER audit_chain ON audit.audit_log")
    op.execute("DROP FUNCTION audit.chain_row()")
    op.execute("DROP FUNCTION audit.canonical(audit.audit_log)")
    op.execute("DROP TABLE audit.audit_log")
