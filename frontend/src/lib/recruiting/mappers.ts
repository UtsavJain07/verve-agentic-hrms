import type {
  AllowedMove as AllowedMoveSource,
  Application,
  ApplicationCard,
  Candidate,
  HirePreview,
  Pipeline,
  Requisition,
  Resume,
  RequisitionCard,
  StageCounts as StageCountsSource,
  TimelineEntry,
} from "@/lib/api/types";

import type {
  AllowedMove,
  ApplicationView,
  CandidateCard,
  ClosedReasonView,
  HirePreviewView,
  JobSummary,
  PipelineView,
  RequisitionView,
  ResumeView,
  StaffRef,
  StageCounts,
  TimelineEntryView,
} from "./types";

/*
 * The API's answers in the shapes the recruiting components take. Each
 * mapper reads only what its view shows, so the views never depend on how
 * the API names a field.
 */

/** A manager as the API refers to them on a job. */
type ManagerRef = RequisitionCard["hiring_manager"];

/** A manager as the API refers to them; their tile has no colour of its own here, so it is drawn neutral. */
export function toStaffRef(source: ManagerRef): StaffRef {
  return { id: source.id, name: source.name, tileColor: "" };
}

/** The board's five stages; the closed ones are counted from the cards themselves. */
export function toStageCounts(source: StageCountsSource): StageCounts {
  return { applied: source.applied, screening: source.screening, interview: source.interview, offer: source.offer, hired: source.hired };
}

export function toJobSummary(source: RequisitionCard): JobSummary {
  return {
    id: source.id,
    title: source.title,
    departmentId: source.department.id,
    department: source.department.name,
    office: source.location.name,
    employmentType: source.employment_type,
    status: source.status,
    hiringManager: toStaffRef(source.hiring_manager),
    openings: source.openings,
    hired: source.hired_count,
    openedAt: source.opened_at,
    closedAt: null,
    counts: toStageCounts(source.stage_counts),
    allowedActions: [...source.allowed_actions],
    version: source.version,
  };
}

export function toRequisitionView(source: Requisition): RequisitionView {
  return {
    ...toJobSummary(source),
    closedAt: source.closed_at,
    locationId: source.location.id,
    gradeFrom: source.grade_from,
    gradeTo: source.grade_to,
    descriptionMd: source.description_md,
    closedReason: source.closed_reason,
  };
}

export function toAllowedMove(source: AllowedMoveSource): AllowedMove {
  return { stage: source.stage, needsReason: source.needs_reason, via: source.via };
}

export function toCandidateCard(source: ApplicationCard): CandidateCard {
  return {
    id: source.id,
    candidateId: source.candidate_id,
    name: source.candidate_name,
    stage: source.stage,
    stageEnteredAt: source.stage_entered_at,
    closedFrom: source.closed_from_stage,
    source: source.source,
    resumeStatus: source.resume_status,
    nextInterviewAt: source.next_interview_at,
    scorecards: source.scorecards,
    offerStatus: source.offer_status,
    allowedMoves: source.allowed_moves.map(toAllowedMove),
    version: source.version,
    pending: false,
  };
}

/** The board: the open and hired applications column by column, then the closed ones, as one list of cards. */
export function toPipelineView(source: Pipeline): PipelineView {
  const applications = [...source.columns.flatMap((column) => column.applications), ...source.closed];
  return { job: toJobSummary(source.requisition), cards: applications.map(toCandidateCard) };
}

/** Why the application was closed, from whichever reason its stage keeps. */
function closedReason(source: Application): ClosedReasonView | null {
  const note = source.closed_note;
  if (source.stage === "rejected" && source.rejection_reason) {
    return { stage: "rejected", reason: source.rejection_reason, note };
  }
  if (source.stage === "withdrawn" && source.withdrawal_reason) {
    return { stage: "withdrawn", reason: source.withdrawal_reason, note };
  }
  return null;
}

export function toCandidateView(source: Candidate): ApplicationView["candidate"] {
  return {
    id: source.id,
    name: `${source.first_name} ${source.last_name}`.trim(),
    firstName: source.first_name,
    lastName: source.last_name,
    email: source.email,
    location: source.location,
    version: source.version,
  };
}

export function toApplicationView(source: Application): ApplicationView {
  return {
    id: source.id,
    jobId: source.requisition_id,
    jobTitle: source.job_title,
    candidate: toCandidateView(source.candidate),
    stage: source.stage,
    stageEnteredAt: source.stage_entered_at,
    closedFrom: source.closed_from_stage,
    appliedAt: source.applied_at,
    source: source.source,
    referredBy: source.referrer_name,
    coverNote: source.cover_note,
    closed: closedReason(source),
    employeeId: source.employee_id,
    allowedMoves: source.allowed_moves.map(toAllowedMove),
    otherApplications: source.other_applications.map((other) => ({
      id: other.id,
      jobId: other.requisition_id,
      jobTitle: other.job_title,
      stage: other.stage,
      appliedAt: other.applied_at,
    })),
    version: source.version,
  };
}

export function toResumeView(source: Resume): ResumeView {
  return {
    status: source.parse_status,
    text: source.text,
    truncated: source.text_truncated,
    pages: source.pages,
    filename: source.filename,
    sizeBytes: source.size_bytes,
    uploadedBy: source.uploaded_by?.name ?? null,
  };
}

export function toTimelineEntryView(source: TimelineEntry): TimelineEntryView {
  return {
    kind: source.kind,
    at: source.at,
    actor: source.actor?.name ?? null,
    from: source.from_stage,
    to: source.to_stage,
    reason: source.reason,
    note: source.note,
  };
}

export function toHirePreviewView(source: HirePreview): HirePreviewView {
  return {
    name: `${source.first_name} ${source.last_name}`.trim(),
    title: source.title,
    department: source.department.name,
    office: source.location.name,
    employmentType: source.employment_type,
    grade: source.grade,
    annualCtc: source.annual_ctc,
    startDate: source.start_date,
    manager: source.manager?.name ?? null,
    workEmail: source.work_email,
    onboardingTasks: source.onboarding_tasks,
    onboardingTemplates: [...source.onboarding_templates],
  };
}
