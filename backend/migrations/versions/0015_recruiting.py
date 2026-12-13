"""Recruiting: job openings, candidates and their applications, interviews and scorecards.

A requisition is a job opening. Its hiring manager drafts it, HR approves it through the approvals
inbox, and it stays open, perhaps on hold for a while, until it is closed as filled or cancelled.
A candidate is one person, told apart by their email address, and applies to a requisition at most
once. An application moves through the pipeline's stages, and `application_moves` keeps every move.
An interview has a panel: one seat per panelist, and each panelist submits one scorecard with a
rating for each of five competencies. Moves and scorecards are history and never change.

A trigger refuses the stage moves the pipeline does not allow, whoever writes them: one stage at a
time forwards and back, to hired only from offer, closing (rejected or withdrawn) only from an open
stage, reopening only to the stage the application was closed from, and nothing out of hired. It
raises SQLSTATE `VR002`. A close also records the stage it was closed from, and that stage changes
only with the stage itself, so a reopen cannot be pointed elsewhere. Inserts are not guarded.

Row-level security, one policy per cell as in the earlier revisions:
- requisitions: HR, admins and the system read all of them, the hiring manager reads theirs in any
  status, and everyone signed in reads an approved one (open, on hold or closed); managers create
  only their own, and a hiring manager never hands a job to someone else; only drafts are deleted;
- applications, their candidates and moves: HR, admins, the system, the job's hiring manager and
  whoever sits on one of the application's interviews read them; HR and admins add them;
- interviews and their seats: HR, admins, the system and the job's hiring manager read and write
  them, and each panelist reads the interviews they sit on and their own seats; only the system
  marks a seat submitted;
- scorecards: each panelist writes their own, and reads it; the others of the application become
  readable to them once they submitted theirs, and to HR, admins and the hiring manager as long as
  they hold no open seat on the application themselves.
A policy looks only at tables before its own in the order requisitions, seats, applications, then
candidates, moves and interviews, then scorecards and their ratings, so no policy recurses.

The revision also widens the lists these tables share with earlier revisions: the recruiting
topics join the outbox's topics and the kinds of notifications, emails and email preferences, and
everyone who chose their email kinds gets the new ones, as a new user would; and an approval may
decide a requisition, since a job opening waits for HR before it opens.

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-11
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0015"
down_revision: str | Sequence[str] | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EARLIER_TOPICS = (
    "leave.requested",
    "leave.decided",
    "leave.cancelled",
    "leave.withdrawn",
    "regularisation.requested",
    "regularisation.decided",
    "approval.reminder",
    "employee.exited",
    "payroll.compute_requested",
    "payroll.computed",
    "payroll.review_requested",
    "payroll.decided",
    "payslip.released",
    "bank_change.requested",
    "bank_change.decided",
    "review.self_submitted",
    "review.completed",
    "announcement.published",
)
NEW_TOPICS = (
    "requisition.requested",
    "requisition.decided",
    "application.received",
    "interview.scheduled",
    "interview.cancelled",
    "scorecard.submitted",
)
# Starts the compute job; nobody is notified of it.
INTERNAL_TOPICS = ("payroll.compute_requested",)
EARLIER_KINDS = tuple(topic for topic in EARLIER_TOPICS if topic not in INTERNAL_TOPICS)
NEW_KINDS = NEW_TOPICS
EARLIER_SUBJECTS = ("leave_request", "regularisation", "payroll_run", "bank_change")
NEW_SUBJECTS = ("requisition",)

EMPLOYMENT_TYPES = ("full_time", "part_time", "contract", "intern")
REQUISITION_STATUSES = ("draft", "pending_approval", "open", "on_hold", "closed")
OPEN_STAGES = ("applied", "screening", "interview", "offer")
CLOSED_STAGES = ("rejected", "withdrawn")
STAGES = (*OPEN_STAGES, "hired", *CLOSED_STAGES)
SOURCES = ("careers", "referral", "sourced", "agency")
REJECTION_REASONS = (
    "skills_mismatch",
    "experience_mismatch",
    "interview_feedback",
    "position_filled",
    "compensation_mismatch",
    "location_mismatch",
    "no_show",
    "duplicate",
    "other",
)
WITHDRAWAL_REASONS = (
    "accepted_other_offer",
    "compensation",
    "location",
    "role_fit",
    "personal",
    "no_response",
    "other",
)
MOVE_REASONS = tuple(dict.fromkeys(REJECTION_REASONS + WITHDRAWAL_REASONS))
INTERVIEW_KINDS = ("screening_call", "technical", "case_study", "hiring_manager", "final")
INTERVIEW_STATUSES = ("scheduled", "completed", "cancelled")
RECOMMENDATIONS = ("strong_no", "no", "yes", "strong_yes")
COMPETENCIES = ("role_skills", "problem_solving", "communication", "collaboration", "ownership")
# The moves between open stages the pipeline allows: one stage at a time, forwards and back; hired
# only from offer.
STEPS = (
    ("applied", "screening"),
    ("screening", "interview"),
    ("interview", "offer"),
    ("offer", "hired"),
    ("screening", "applied"),
    ("interview", "screening"),
    ("offer", "interview"),
)

ENTITY_COLUMNS = """
            created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            version integer NOT NULL"""

# The context helpers, as in the earlier revisions: a revision is a frozen copy, so they are
# repeated here rather than imported.
UID = "(SELECT app.current_user_id())"
ME = "(SELECT app.current_employee_id())"
ROLE = "(SELECT app.current_app_role())"


def role_in(*roles: str) -> str:
    """Return the condition "the context's role is one of `roles`"."""
    names = ", ".join(f"'{role}'" for role in roles)
    return f"{ROLE} IN ({names})"


def hiring_manager_of(table: str) -> str:
    """Return the condition "I am the hiring manager of the row's requisition"."""
    mine = f"r.id = {table}.requisition_id AND r.hiring_manager_id = {ME}"
    # Built only from this module's constants; nothing here comes from input.
    return f"EXISTS (SELECT 1 FROM app.requisitions r WHERE {mine})"  # noqa: S608


SYSTEM = role_in("system")
PEOPLE_ADMINS = role_in("hr", "admin", "system")
SIGNED_IN = f"({UID} IS NOT NULL OR {ROLE} = 'system')"
# An approved job is readable by everyone signed in: the panel cannot be asked instead, since the
# seats' policy already looks at requisitions.
APPROVED = "status IN ('open', 'on_hold', 'closed')"
REQUISITION_READERS = f"{PEOPLE_ADMINS} OR hiring_manager_id = {ME} OR ({APPROVED} AND {SIGNED_IN})"
REQUISITION_CREATORS = f"{PEOPLE_ADMINS} OR ({role_in('manager')} AND hiring_manager_id = {ME})"
# USING and WITH CHECK alike: a hiring manager cannot hand the job to someone else.
REQUISITION_WRITERS = f"{PEOPLE_ADMINS} OR hiring_manager_id = {ME}"
DRAFT_DELETERS = f"status = 'draft' AND ({REQUISITION_WRITERS})"
SEAT_READERS = (
    f"employee_id = {ME} OR {PEOPLE_ADMINS} OR {hiring_manager_of('interview_panelists')}"
)
SEAT_WRITERS = f"{PEOPLE_ADMINS} OR {hiring_manager_of('interview_panelists')}"
# Whoever sits on one of the application's interviews sees it, whatever their role.
MY_SEAT = (
    "EXISTS (SELECT 1 FROM app.interview_panelists p "  # noqa: S608
    f"WHERE p.application_id = applications.id AND p.employee_id = {ME})"
)
APPLICATION_READERS = f"{PEOPLE_ADMINS} OR {hiring_manager_of('applications')} OR {MY_SEAT}"
APPLICATION_WRITERS = f"{PEOPLE_ADMINS} OR {hiring_manager_of('applications')}"
# A candidate, and a move, follow the applications: the subquery sees only those the caller may.
CANDIDATE_READERS = (
    f"{PEOPLE_ADMINS} OR "  # noqa: S608
    "EXISTS (SELECT 1 FROM app.applications a WHERE a.candidate_id = candidates.id)"
)
VISIBLE_APPLICATION = (
    "EXISTS (SELECT 1 FROM app.applications a WHERE a.id = application_moves.application_id)"
)
MOVE_WRITERS = f"{PEOPLE_ADMINS} OR {hiring_manager_of('application_moves')}"
SITS_ON_IT = (
    "EXISTS (SELECT 1 FROM app.interview_panelists p "  # noqa: S608
    f"WHERE p.interview_id = interviews.id AND p.employee_id = {ME})"
)
INTERVIEW_READERS = f"{PEOPLE_ADMINS} OR {hiring_manager_of('interviews')} OR {SITS_ON_IT}"
INTERVIEW_WRITERS = f"{PEOPLE_ADMINS} OR {hiring_manager_of('interviews')}"
# Nobody with an open seat on the application, HR included, sees anyone else's scorecard: they
# would no longer judge on their own. A seat of a cancelled interview is never submitted, so it
# does not count as open.
MY_OPEN_SEAT = (
    "EXISTS (SELECT 1 FROM app.interview_panelists p "  # noqa: S608
    "JOIN app.interviews i ON i.id = p.interview_id "
    f"WHERE p.application_id = scorecards.application_id AND p.employee_id = {ME} "
    "AND p.submitted_at IS NULL AND i.status <> 'cancelled')"
)
MY_SUBMITTED_SEAT = (
    "EXISTS (SELECT 1 FROM app.interview_panelists p "  # noqa: S608
    f"WHERE p.application_id = scorecards.application_id AND p.employee_id = {ME} "
    "AND p.submitted_at IS NOT NULL)"
)
SCORECARD_READERS = (
    f"interviewer_id = {ME} OR (NOT {MY_OPEN_SEAT} AND "
    f"({PEOPLE_ADMINS} OR {hiring_manager_of('scorecards')} OR {MY_SUBMITTED_SEAT}))"
)
# Nobody writes a scorecard for someone else, the system included.
SCORECARD_WRITERS = f"interviewer_id = {ME}"
VISIBLE_SCORECARD = (
    "EXISTS (SELECT 1 FROM app.scorecards s WHERE s.id = scorecard_ratings.scorecard_id)"
)
MY_SCORECARD = (
    "EXISTS (SELECT 1 FROM app.scorecards s "  # noqa: S608
    f"WHERE s.id = scorecard_ratings.scorecard_id AND s.interviewer_id = {ME})"
)

# (table, command, condition), in the order above. For UPDATE the condition is both USING and
# WITH CHECK.
POLICIES: tuple[tuple[str, str, str], ...] = (
    ("app.requisitions", "SELECT", REQUISITION_READERS),
    ("app.requisitions", "INSERT", REQUISITION_CREATORS),
    ("app.requisitions", "UPDATE", REQUISITION_WRITERS),
    ("app.requisitions", "DELETE", DRAFT_DELETERS),
    ("app.interview_panelists", "SELECT", SEAT_READERS),
    ("app.interview_panelists", "INSERT", SEAT_WRITERS),
    # Only `submitted_at` changes, with the scorecard, inside a system block.
    ("app.interview_panelists", "UPDATE", SYSTEM),
    ("app.interview_panelists", "DELETE", SEAT_WRITERS),
    ("app.applications", "SELECT", APPLICATION_READERS),
    ("app.applications", "INSERT", PEOPLE_ADMINS),
    ("app.applications", "UPDATE", APPLICATION_WRITERS),
    ("app.candidates", "SELECT", CANDIDATE_READERS),
    ("app.candidates", "INSERT", PEOPLE_ADMINS),
    ("app.candidates", "UPDATE", PEOPLE_ADMINS),
    ("app.application_moves", "SELECT", VISIBLE_APPLICATION),
    ("app.application_moves", "INSERT", MOVE_WRITERS),
    ("app.interviews", "SELECT", INTERVIEW_READERS),
    ("app.interviews", "INSERT", INTERVIEW_WRITERS),
    ("app.interviews", "UPDATE", INTERVIEW_WRITERS),
    ("app.scorecards", "SELECT", SCORECARD_READERS),
    ("app.scorecards", "INSERT", SCORECARD_WRITERS),
    ("app.scorecard_ratings", "SELECT", VISIBLE_SCORECARD),
    ("app.scorecard_ratings", "INSERT", MY_SCORECARD),
)
TABLES = tuple(dict.fromkeys(table for table, _, _ in POLICIES))
# Candidates stay (erasing them comes later), applications are closed and interviews cancelled.
NEVER_DELETED = ("app.candidates", "app.applications", "app.interviews")
# History: written once, never changed.
INSERT_ONLY = ("app.application_moves", "app.scorecards", "app.scorecard_ratings")


def upgrade() -> None:
    """Widen the shared lists, then create the tables, the stage guard and the policies."""
    set_topics(EARLIER_TOPICS + NEW_TOPICS, EARLIER_KINDS + NEW_KINDS)
    add_preferred_kinds(NEW_KINDS)
    set_check(
        "app.approvals",
        "ck_approvals_subject_type",
        f"subject_type IN ({quoted(EARLIER_SUBJECTS + NEW_SUBJECTS)})",
    )
    create_requisitions_and_candidates()
    create_applications()
    create_interviews()
    create_scorecards()
    create_stage_guard()
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    for table, command, condition in POLICIES:
        op.execute(create_policy(table, command, condition))
    op.execute(f"REVOKE DELETE ON {', '.join(NEVER_DELETED)} FROM verve_app")
    op.execute(f"REVOKE UPDATE, DELETE ON {', '.join(INSERT_ONLY)} FROM verve_app")


def downgrade() -> None:
    """Drop the tables and the stage guard, then narrow the lists again.

    Rows of what this revision added go with them.
    """
    # One statement: the interviews' policy refers to the seats, whose key refers to the
    # interviews, so neither table can be dropped before the other.
    op.execute(f"DROP TABLE {', '.join(reversed(TABLES))}")
    op.execute("DROP FUNCTION app.application_stage_guard()")
    subjects = quoted(NEW_SUBJECTS)
    op.execute(f"DELETE FROM app.approvals WHERE subject_type IN ({subjects})")  # noqa: S608
    set_check(
        "app.approvals",
        "ck_approvals_subject_type",
        f"subject_type IN ({quoted(EARLIER_SUBJECTS)})",
    )
    remove_topics(NEW_TOPICS)
    set_topics(EARLIER_TOPICS, EARLIER_KINDS)


def create_requisitions_and_candidates() -> None:
    """Create the job openings and the candidates."""
    op.execute(
        f"""
        CREATE TABLE app.requisitions (
            id uuid NOT NULL DEFAULT uuidv7(),
            title text NOT NULL,
            department_id uuid NOT NULL,
            location_id uuid NOT NULL,
            employment_type text NOT NULL,
            grade_from text,
            grade_to text,
            openings smallint NOT NULL,
            hired_count smallint NOT NULL DEFAULT 0,
            hiring_manager_id uuid NOT NULL,
            description_md text NOT NULL,
            status text NOT NULL,
            closed_reason text,
            submitted_at timestamptz,
            opened_at timestamptz,
            closed_at timestamptz,
            created_by uuid NOT NULL,{ENTITY_COLUMNS},
            CONSTRAINT pk_requisitions PRIMARY KEY (id),
            CONSTRAINT fk_requisitions_department_id_departments
                FOREIGN KEY (department_id) REFERENCES app.departments (id),
            CONSTRAINT fk_requisitions_location_id_locations
                FOREIGN KEY (location_id) REFERENCES app.locations (id),
            CONSTRAINT fk_requisitions_hiring_manager_id_employees
                FOREIGN KEY (hiring_manager_id) REFERENCES app.employees (id),
            CONSTRAINT fk_requisitions_created_by_users
                FOREIGN KEY (created_by) REFERENCES app.users (id),
            CONSTRAINT ck_requisitions_title CHECK (char_length(title) BETWEEN 3 AND 120),
            CONSTRAINT ck_requisitions_employment_type
                CHECK (employment_type IN ({quoted(EMPLOYMENT_TYPES)})),
            CONSTRAINT ck_requisitions_grade_from CHECK (char_length(grade_from) BETWEEN 1 AND 20),
            CONSTRAINT ck_requisitions_grade_to CHECK (char_length(grade_to) BETWEEN 1 AND 20),
            -- A grade band has both ends or neither.
            CONSTRAINT ck_requisitions_grade_band CHECK ((grade_from IS NULL) = (grade_to IS NULL)),
            CONSTRAINT ck_requisitions_openings CHECK (openings BETWEEN 1 AND 50),
            CONSTRAINT ck_requisitions_hired_count CHECK (hired_count BETWEEN 0 AND openings),
            CONSTRAINT ck_requisitions_description_md
                CHECK (char_length(description_md) BETWEEN 1 AND 20000),
            CONSTRAINT ck_requisitions_status CHECK (status IN ({quoted(REQUISITION_STATUSES)})),
            CONSTRAINT ck_requisitions_closed_reason
                CHECK (closed_reason IN ('filled', 'cancelled')),
            -- A closed job says why and when it closed.
            CONSTRAINT ck_requisitions_closed
                CHECK ((status = 'closed') = (closed_reason IS NOT NULL AND closed_at IS NOT NULL)),
            -- An approved job was opened, even when it is on hold or closed now.
            CONSTRAINT ck_requisitions_opened_at
                CHECK (status IN ('draft', 'pending_approval') OR opened_at IS NOT NULL),
            -- Only a job waiting for HR has a pending submission.
            CONSTRAINT ck_requisitions_submitted_at
                CHECK ((status = 'pending_approval') = (submitted_at IS NOT NULL))
        )
        """
    )
    op.execute("CREATE INDEX ix_requisitions_status ON app.requisitions (status)")
    op.execute(
        "CREATE INDEX ix_requisitions_hiring_manager_id ON app.requisitions (hiring_manager_id)"
    )
    op.execute("CREATE INDEX ix_requisitions_department_id ON app.requisitions (department_id)")
    op.execute(
        f"""
        CREATE TABLE app.candidates (
            id uuid NOT NULL DEFAULT uuidv7(),
            first_name text NOT NULL,
            last_name text NOT NULL,
            email text NOT NULL,
            location text,
            created_by uuid,{ENTITY_COLUMNS},
            CONSTRAINT pk_candidates PRIMARY KEY (id),
            CONSTRAINT uq_candidates_email UNIQUE (email),
            -- NULL: the candidate came through the careers form.
            CONSTRAINT fk_candidates_created_by_users
                FOREIGN KEY (created_by) REFERENCES app.users (id),
            CONSTRAINT ck_candidates_first_name CHECK (char_length(first_name) BETWEEN 1 AND 100),
            CONSTRAINT ck_candidates_last_name CHECK (char_length(last_name) BETWEEN 1 AND 100),
            CONSTRAINT ck_candidates_email CHECK (char_length(email) BETWEEN 3 AND 254),
            -- Addresses are compared as written, so they are stored lower-cased.
            CONSTRAINT ck_candidates_email_lower CHECK (email = lower(email)),
            CONSTRAINT ck_candidates_location CHECK (char_length(location) <= 80)
        )
        """
    )


def create_applications() -> None:
    """Create the applications and their moves."""
    op.execute(
        f"""
        CREATE TABLE app.applications (
            id uuid NOT NULL DEFAULT uuidv7(),
            requisition_id uuid NOT NULL,
            candidate_id uuid NOT NULL,
            stage text NOT NULL,
            stage_entered_at timestamptz NOT NULL,
            source text NOT NULL,
            referred_by uuid,
            cover_note text,
            rejection_reason text,
            withdrawal_reason text,
            closed_note text,
            closed_from_stage text,
            employee_id uuid,
            hired_at timestamptz,
            applied_at timestamptz NOT NULL,
            created_by uuid,{ENTITY_COLUMNS},
            CONSTRAINT pk_applications PRIMARY KEY (id),
            -- One application per candidate and job.
            CONSTRAINT uq_applications_candidate_id_requisition_id
                UNIQUE (candidate_id, requisition_id),
            -- What the composite keys of the moves, interviews and offers refer to, so that each
            -- names the application's own job.
            CONSTRAINT uq_applications_id_requisition_id UNIQUE (id, requisition_id),
            CONSTRAINT uq_applications_employee_id UNIQUE (employee_id),
            CONSTRAINT fk_applications_requisition_id_requisitions
                FOREIGN KEY (requisition_id) REFERENCES app.requisitions (id),
            CONSTRAINT fk_applications_candidate_id_candidates
                FOREIGN KEY (candidate_id) REFERENCES app.candidates (id),
            CONSTRAINT fk_applications_referred_by_employees
                FOREIGN KEY (referred_by) REFERENCES app.employees (id),
            CONSTRAINT fk_applications_employee_id_employees
                FOREIGN KEY (employee_id) REFERENCES app.employees (id),
            -- NULL: the application came through the careers form.
            CONSTRAINT fk_applications_created_by_users
                FOREIGN KEY (created_by) REFERENCES app.users (id),
            CONSTRAINT ck_applications_stage CHECK (stage IN ({quoted(STAGES)})),
            CONSTRAINT ck_applications_source CHECK (source IN ({quoted(SOURCES)})),
            CONSTRAINT ck_applications_cover_note CHECK (char_length(cover_note) <= 2000),
            CONSTRAINT ck_applications_rejection_reason
                CHECK (rejection_reason IN ({quoted(REJECTION_REASONS)})),
            CONSTRAINT ck_applications_rejected
                CHECK ((stage = 'rejected') = (rejection_reason IS NOT NULL)),
            CONSTRAINT ck_applications_withdrawal_reason
                CHECK (withdrawal_reason IN ({quoted(WITHDRAWAL_REASONS)})),
            CONSTRAINT ck_applications_withdrawn
                CHECK ((stage = 'withdrawn') = (withdrawal_reason IS NOT NULL)),
            CONSTRAINT ck_applications_closed_note CHECK (char_length(closed_note) <= 500),
            CONSTRAINT ck_applications_closed_from_stage
                CHECK (closed_from_stage IN ({quoted(OPEN_STAGES)})),
            -- A closed application remembers where it was closed, to reopen there.
            CONSTRAINT ck_applications_closed
                CHECK ((stage IN ({quoted(CLOSED_STAGES)})) = (closed_from_stage IS NOT NULL)),
            -- The reason "other" says what it was.
            CONSTRAINT ck_applications_other_reason CHECK (
                'other' NOT IN (coalesce(rejection_reason, ''), coalesce(withdrawal_reason, ''))
                OR closed_note IS NOT NULL
            ),
            -- A hired candidate became an employee, and only then.
            CONSTRAINT ck_applications_hired
                CHECK ((stage = 'hired') = (employee_id IS NOT NULL AND hired_at IS NOT NULL)),
            CONSTRAINT ck_applications_referred_by
                CHECK (referred_by IS NULL OR source = 'referral')
        )
        """
    )
    # Lookups by candidate use the unique index on (candidate_id, requisition_id).
    op.execute(
        "CREATE INDEX ix_applications_requisition_id_stage "
        "ON app.applications (requisition_id, stage)"
    )
    op.execute(
        f"""
        CREATE TABLE app.application_moves (
            id uuid NOT NULL DEFAULT uuidv7(),
            application_id uuid NOT NULL,
            requisition_id uuid NOT NULL,
            from_stage text,
            to_stage text NOT NULL,
            reason text,
            note text,
            moved_by uuid,
            moved_at timestamptz NOT NULL,
            CONSTRAINT pk_application_moves PRIMARY KEY (id),
            CONSTRAINT fk_application_moves_application_id_requisition_id_applications
                FOREIGN KEY (application_id, requisition_id)
                REFERENCES app.applications (id, requisition_id),
            -- NULL: the careers form.
            CONSTRAINT fk_application_moves_moved_by_users
                FOREIGN KEY (moved_by) REFERENCES app.users (id),
            -- NULL: the move that created the application.
            CONSTRAINT ck_application_moves_from_stage CHECK (from_stage IN ({quoted(STAGES)})),
            CONSTRAINT ck_application_moves_to_stage CHECK (to_stage IN ({quoted(STAGES)})),
            -- A rejection or withdrawal reason, for a move that closed the application.
            CONSTRAINT ck_application_moves_reason CHECK (reason IN ({quoted(MOVE_REASONS)})),
            CONSTRAINT ck_application_moves_note CHECK (char_length(note) <= 500)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_application_moves_application_id_moved_at "
        "ON app.application_moves (application_id, moved_at)"
    )


def create_interviews() -> None:
    """Create the interviews and their panel seats."""
    op.execute(
        f"""
        CREATE TABLE app.interviews (
            id uuid NOT NULL DEFAULT uuidv7(),
            application_id uuid NOT NULL,
            requisition_id uuid NOT NULL,
            kind text NOT NULL,
            starts_at timestamptz NOT NULL,
            ends_at timestamptz NOT NULL,
            mode text NOT NULL,
            location_id uuid,
            meeting_link text,
            panel_ids uuid[] NOT NULL,
            status text NOT NULL,
            cancel_reason text,
            scheduled_by uuid NOT NULL,{ENTITY_COLUMNS},
            CONSTRAINT pk_interviews PRIMARY KEY (id),
            -- What the seats and scorecards refer to, so that each names the interview's own
            -- application and job.
            CONSTRAINT uq_interviews_id_application_id_requisition_id
                UNIQUE (id, application_id, requisition_id),
            CONSTRAINT fk_interviews_application_id_requisition_id_applications
                FOREIGN KEY (application_id, requisition_id)
                REFERENCES app.applications (id, requisition_id),
            CONSTRAINT fk_interviews_location_id_locations
                FOREIGN KEY (location_id) REFERENCES app.locations (id),
            CONSTRAINT fk_interviews_scheduled_by_users
                FOREIGN KEY (scheduled_by) REFERENCES app.users (id),
            CONSTRAINT ck_interviews_kind CHECK (kind IN ({quoted(INTERVIEW_KINDS)})),
            CONSTRAINT ck_interviews_mode CHECK (mode IN ('video', 'onsite')),
            CONSTRAINT ck_interviews_status CHECK (status IN ({quoted(INTERVIEW_STATUSES)})),
            -- An interview ends after it starts, at most four hours later.
            CONSTRAINT ck_interviews_slot
                CHECK (starts_at < ends_at AND ends_at <= starts_at + interval '4 hours'),
            -- An onsite interview is at an office, a video interview has a link.
            CONSTRAINT ck_interviews_location_id
                CHECK ((mode = 'onsite') = (location_id IS NOT NULL)),
            CONSTRAINT ck_interviews_meeting_link
                CHECK ((mode = 'video') = (meeting_link IS NOT NULL)),
            CONSTRAINT ck_interviews_meeting_link_length CHECK (char_length(meeting_link) <= 200),
            CONSTRAINT ck_interviews_cancel_reason
                CHECK ((status = 'cancelled') = (cancel_reason IS NOT NULL)),
            CONSTRAINT ck_interviews_cancel_reason_length
                CHECK (char_length(cancel_reason) <= 500),
            -- Who sits on it, for display; the seats are what access and scorecards use.
            CONSTRAINT ck_interviews_panel_ids CHECK (cardinality(panel_ids) BETWEEN 1 AND 5)
        )
        """
    )
    op.execute("CREATE INDEX ix_interviews_application_id ON app.interviews (application_id)")
    op.execute("CREATE INDEX ix_interviews_requisition_id ON app.interviews (requisition_id)")
    op.execute("CREATE INDEX ix_interviews_starts_at ON app.interviews (starts_at)")
    op.execute(
        """
        CREATE TABLE app.interview_panelists (
            interview_id uuid NOT NULL,
            employee_id uuid NOT NULL,
            application_id uuid NOT NULL,
            requisition_id uuid NOT NULL,
            submitted_at timestamptz,
            created_at timestamptz NOT NULL,
            CONSTRAINT pk_interview_panelists PRIMARY KEY (interview_id, employee_id),
            -- Named after its first column: the full name would be longer than PostgreSQL allows.
            CONSTRAINT fk_interview_panelists_interview_id_interviews
                FOREIGN KEY (interview_id, application_id, requisition_id)
                REFERENCES app.interviews (id, application_id, requisition_id),
            CONSTRAINT fk_interview_panelists_employee_id_employees
                FOREIGN KEY (employee_id) REFERENCES app.employees (id)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_interview_panelists_employee_id ON app.interview_panelists (employee_id)"
    )
    op.execute(
        "CREATE INDEX ix_interview_panelists_application_id_employee_id "
        "ON app.interview_panelists (application_id, employee_id)"
    )


def create_scorecards() -> None:
    """Create the scorecards and their ratings."""
    op.execute(
        f"""
        CREATE TABLE app.scorecards (
            id uuid NOT NULL DEFAULT uuidv7(),
            interview_id uuid NOT NULL,
            interviewer_id uuid NOT NULL,
            application_id uuid NOT NULL,
            requisition_id uuid NOT NULL,
            recommendation text NOT NULL,
            notes text NOT NULL,
            submitted_at timestamptz NOT NULL,
            created_at timestamptz NOT NULL,
            CONSTRAINT pk_scorecards PRIMARY KEY (id),
            CONSTRAINT uq_scorecards_interview_id_interviewer_id
                UNIQUE (interview_id, interviewer_id),
            -- A scorecard is written on a seat, and a seat with a scorecard cannot be removed.
            CONSTRAINT fk_scorecards_interview_id_interviewer_id_interview_panelists
                FOREIGN KEY (interview_id, interviewer_id)
                REFERENCES app.interview_panelists (interview_id, employee_id),
            -- Named after its first column: the full name would be longer than PostgreSQL allows.
            CONSTRAINT fk_scorecards_interview_id_interviews
                FOREIGN KEY (interview_id, application_id, requisition_id)
                REFERENCES app.interviews (id, application_id, requisition_id),
            CONSTRAINT ck_scorecards_recommendation
                CHECK (recommendation IN ({quoted(RECOMMENDATIONS)})),
            CONSTRAINT ck_scorecards_notes CHECK (char_length(notes) BETWEEN 1 AND 4000)
        )
        """
    )
    op.execute("CREATE INDEX ix_scorecards_application_id ON app.scorecards (application_id)")
    op.execute(
        f"""
        CREATE TABLE app.scorecard_ratings (
            scorecard_id uuid NOT NULL,
            competency text NOT NULL,
            rating smallint NOT NULL,
            CONSTRAINT pk_scorecard_ratings PRIMARY KEY (scorecard_id, competency),
            CONSTRAINT fk_scorecard_ratings_scorecard_id_scorecards
                FOREIGN KEY (scorecard_id) REFERENCES app.scorecards (id),
            CONSTRAINT ck_scorecard_ratings_competency
                CHECK (competency IN ({quoted(COMPETENCIES)})),
            CONSTRAINT ck_scorecard_ratings_rating CHECK (rating BETWEEN 1 AND 4)
        )
        """
    )


def create_stage_guard() -> None:
    """Create the trigger that refuses the stage moves the pipeline does not allow."""
    op.execute(
        f"""
        CREATE FUNCTION app.application_stage_guard() RETURNS trigger
        LANGUAGE plpgsql SECURITY INVOKER SET search_path = pg_catalog, app
        AS $$
        BEGIN
            IF NEW.stage IS NOT DISTINCT FROM OLD.stage THEN
                IF NEW.closed_from_stage IS DISTINCT FROM OLD.closed_from_stage THEN
                    RAISE EXCEPTION USING
                        ERRCODE = 'VR002',
                        MESSAGE = format(
                            'application %s keeps the stage it was closed from', OLD.id
                        );
                END IF;
                RETURN NEW;
            END IF;
            IF (
                (OLD.stage, NEW.stage) IN ({pairs(STEPS)})
                OR (
                    OLD.stage IN ({quoted(OPEN_STAGES)})
                    AND NEW.stage IN ({quoted(CLOSED_STAGES)})
                    AND NEW.closed_from_stage = OLD.stage
                )
                OR (OLD.stage IN ({quoted(CLOSED_STAGES)}) AND NEW.stage = OLD.closed_from_stage)
            ) IS NOT TRUE THEN
                RAISE EXCEPTION USING
                    ERRCODE = 'VR002',
                    MESSAGE = format(
                        'application %s cannot move from %s to %s', OLD.id, OLD.stage, NEW.stage
                    );
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER applications_stage_guard "
        "BEFORE UPDATE OF stage, closed_from_stage ON app.applications "
        "FOR EACH ROW EXECUTE FUNCTION app.application_stage_guard()"
    )


# The SQL below is built from this file's constants only.


def policy_name(table: str, command: str) -> str:
    """Return the policy's name, such as `applications_select`."""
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


def pairs(values: Sequence[tuple[str, str]]) -> str:
    """Return the pairs as a list of SQL row constructors of string literals."""
    return ", ".join(f"('{first}', '{second}')" for first, second in values)


def set_check(table: str, name: str, condition: str) -> None:
    """Replace the CHECK constraint `name` of `table` with one on `condition`."""
    op.execute(
        f"ALTER TABLE {table} DROP CONSTRAINT {name}, ADD CONSTRAINT {name} CHECK ({condition})"
    )


def set_topics(topics: Sequence[str], kinds: Sequence[str]) -> None:
    """Let the outbox hold `topics`, and notifications, emails and preferences `kinds`."""
    kind_array = f"ARRAY[{quoted(kinds)}]::text[]"
    set_check("app.domain_events", "ck_domain_events_topic", f"topic IN ({quoted(topics)})")
    set_check("app.notifications", "ck_notifications_kind", f"kind IN ({quoted(kinds)})")
    set_check("app.email_outbox", "ck_email_outbox_kind", f"kind IN ({quoted(kinds)})")
    set_check(
        "app.notification_preferences",
        "ck_notification_preferences_email_kinds",
        f"email_kinds <@ {kind_array}",
    )
    op.execute(
        "ALTER TABLE app.notification_preferences "
        f"ALTER COLUMN email_kinds SET DEFAULT {kind_array}"
    )


def add_preferred_kinds(kinds: Sequence[str]) -> None:
    """Email new kinds to everyone who chose their email kinds, as to a new user."""
    added = f"ARRAY[{quoted(kinds)}]::text[]"
    op.execute(f"UPDATE app.notification_preferences SET email_kinds = email_kinds || {added}")  # noqa: S608


def remove_topics(topics: Sequence[str]) -> None:
    """Delete the events, notifications and emails of `topics`, and forget them as preferences."""
    listed = quoted(topics)
    for table, column in (
        ("app.domain_events", "topic"),
        ("app.notifications", "kind"),
        ("app.email_outbox", "kind"),
    ):
        op.execute(f"DELETE FROM {table} WHERE {column} IN ({listed})")  # noqa: S608
    kinds = "email_kinds"
    for topic in topics:
        kinds = f"array_remove({kinds}, '{topic}')"
    op.execute(f"UPDATE app.notification_preferences SET email_kinds = {kinds}")  # noqa: S608
