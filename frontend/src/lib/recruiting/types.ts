import type {
  ApplicationSource as ApiApplicationSource,
  ApplicationStage,
  ClosedReason,
  EmploymentType,
  OfferStatus as ApiOfferStatus,
  RejectionReason as ApiRejectionReason,
  RequisitionAction as ApiRequisitionAction,
  RequisitionStatus as ApiRequisitionStatus,
  WithdrawalReason as ApiWithdrawalReason,
} from "@/lib/api/types";

/*
 * The recruiting pages' own view of jobs, pipelines and applications.
 * Components take these small shapes as props; lib/recruiting/mappers.ts
 * builds them from the API's answers, so the components never depend on how
 * the API happens to name a field. The lists of values (stages, reasons,
 * statuses) are the API's own, so a value the API adds shows up here as a
 * type error rather than as a blank on screen.
 */

/** Where an application stands: five steps forward, or closed as rejected or withdrawn. */
export type Stage = ApplicationStage;
/** The stages a candidate is still moving through. */
export type OpenStage = Extract<Stage, "applied" | "screening" | "interview" | "offer">;
/** The board's five columns: the open stages, then Hired. */
export type BoardStage = OpenStage | "hired";
/** The two ways an application closes, each with its own list of reasons. */
export type ClosedStage = Extract<Stage, "rejected" | "withdrawn">;

export type ApplicationSource = ApiApplicationSource;
/** How far reading the resume's text got. */
export type ParseStatus = "pending" | "parsed" | "empty" | "encrypted" | "unreadable" | "timed_out";
export type OfferStatus = ApiOfferStatus;
export type RequisitionStatus = ApiRequisitionStatus;
/** Why a job was closed: every opening filled, or the hiring called off. */
export type JobClosedReason = ClosedReason;

export type RejectionReason = ApiRejectionReason;
export type WithdrawalReason = ApiWithdrawalReason;
export type CloseReason = RejectionReason | WithdrawalReason;

/** A stage the viewer may move an application to, as the API lists it on every card. */
export interface AllowedMove {
  stage: Stage;
  /** Rejected and withdrawn need a reason from their own list. */
  needsReason: boolean;
  /** "hire" for Hired: it opens the hire dialog, because only a hire reaches that stage. */
  via: "move" | "hire";
}

/** A move as the board asks the page for it: where to and, for a closed stage, why. */
export interface MoveChoice {
  to: Stage;
  reason: CloseReason | null;
  /** Required when the reason is "other". */
  note: string | null;
}

/** Someone chosen from the people search (a hiring manager, a referrer); forms send only the id. */
export interface PersonChoice {
  id: string;
  name: string;
  code: string;
  title: string;
  tile_color: string;
}

/** Someone on the staff as these pages show them: a tile and a name. */
export interface StaffRef {
  id: string;
  name: string;
  /** The avatar tile's colour (#rrggbb); a neutral tile is drawn when it is empty. */
  tileColor: string;
}

/** How many of a job's applications the viewer may see are in each of the board's stages. */
export type StageCounts = Record<BoardStage, number>;

/** A job on the jobs page and above its pipeline. */
export interface JobSummary {
  id: string;
  title: string;
  departmentId: string;
  department: string;
  office: string;
  employmentType: EmploymentType;
  status: RequisitionStatus;
  hiringManager: StaffRef;
  openings: number;
  hired: number;
  /** When it first opened (ISO timestamp), or null while it is a draft or waiting for approval. */
  openedAt: string | null;
  /** When it closed (ISO timestamp); only the job in full says, so it is null on the jobs list. */
  closedAt: string | null;
  counts: StageCounts;
  /** What the viewer may do with the job next. */
  allowedActions: RequisitionAction[];
  /** For If-Match on edits and status changes. */
  version: number;
}

/** What the viewer may do to a job next; the API lists them on every requisition. */
export type RequisitionAction = ApiRequisitionAction;

/** One job in full, as its drawer shows and edits it. */
export interface RequisitionView extends JobSummary {
  locationId: string;
  /** The grade band, both ends or neither. */
  gradeFrom: string | null;
  gradeTo: string | null;
  descriptionMd: string;
  closedReason: JobClosedReason | null;
}

/** An application as a card on the job's board. */
export interface CandidateCard {
  /** The application's id: the card stands for one candidate's application to this job. */
  id: string;
  candidateId: string;
  name: string;
  stage: Stage;
  /** When the application entered its stage (ISO timestamp). */
  stageEnteredAt: string;
  /** For a rejected or withdrawn application, the stage it was closed from (where reopening takes it). */
  closedFrom: Stage | null;
  source: ApplicationSource;
  /** Null when no resume was uploaded. */
  resumeStatus: ParseStatus | null;
  /** When the next scheduled interview starts (ISO timestamp), or null when none is scheduled. */
  nextInterviewAt: string | null;
  /** The scorecards the viewer may see. */
  scorecards: number;
  /** The live offer's status; HR alone sees it, so it is null for everyone else. */
  offerStatus: OfferStatus | null;
  /** Where the viewer may move it; the API decides, from the same table it checks moves with. */
  allowedMoves: AllowedMove[];
  /** For If-Match on the next move. */
  version: number;
  /** True while a move is on its way to the API: the card waits for the answer before it moves again. */
  pending: boolean;
}

/** A job's board: the job, and every application the viewer may see. */
export interface PipelineView {
  job: JobSummary;
  cards: CandidateCard[];
}

/** Why an application was closed. */
export interface ClosedReasonView {
  stage: ClosedStage;
  reason: CloseReason;
  note: string | null;
}

/** Another application of the same candidate that the viewer may see. */
export interface OtherApplication {
  id: string;
  jobId: string;
  jobTitle: string;
  stage: Stage;
  /** When it was made (ISO timestamp). */
  appliedAt: string;
}

/** One application in full, as the candidate drawer shows it. */
export interface ApplicationView {
  id: string;
  jobId: string;
  jobTitle: string;
  candidate: {
    id: string;
    name: string;
    firstName: string;
    lastName: string;
    email: string;
    location: string | null;
    /** For If-Match on an edit of the candidate's details. */
    version: number;
  };
  stage: Stage;
  stageEnteredAt: string;
  closedFrom: Stage | null;
  appliedAt: string;
  source: ApplicationSource;
  /** Who referred them, when the source is a referral. */
  referredBy: string | null;
  coverNote: string | null;
  /** Set while the application is rejected or withdrawn. */
  closed: ClosedReasonView | null;
  /** The person record a hire created, to link to their profile. */
  employeeId: string | null;
  allowedMoves: AllowedMove[];
  /** The candidate's other applications the viewer may see, newest first. */
  otherApplications: OtherApplication[];
  version: number;
}

/** What happened to an application, one line of its timeline. */
export type TimelineKind =
  | "moved"
  | "interview_scheduled"
  | "interview_cancelled"
  | "scorecard_submitted"
  | "offer_created"
  | "offer_sent"
  | "offer_accepted"
  | "offer_declined"
  | "offer_withdrawn";

export interface TimelineEntryView {
  kind: TimelineKind;
  /** When it happened (ISO timestamp). */
  at: string;
  /** Who did it; null for what the system did on its own. */
  actor: string | null;
  from: Stage | null;
  to: Stage | null;
  reason: CloseReason | null;
  note: string | null;
}

/** An application's resume: the file, and how far reading its text got. */
export interface ResumeView {
  status: ParseStatus;
  /** The text read out of the file, once parsed. */
  text: string | null;
  /** True when the text was cut short at the API's limit. */
  truncated: boolean;
  pages: number | null;
  filename: string;
  sizeBytes: number;
  uploadedBy: string | null;
}

/** What hiring will create, as the hire dialog shows it before anything is written. */
export interface HirePreviewView {
  name: string;
  title: string;
  department: string;
  office: string;
  employmentType: EmploymentType;
  grade: string;
  /** The yearly cost to company, as the API's decimal text. */
  annualCtc: string;
  /** "YYYY-MM-DD". */
  startDate: string;
  manager: string | null;
  /** The suggested work email, which HR may change. */
  workEmail: string;
  onboardingTasks: number;
  onboardingTemplates: string[];
}
