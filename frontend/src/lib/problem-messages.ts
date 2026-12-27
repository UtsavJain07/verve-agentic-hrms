import { ProblemError, type Problem } from "@/lib/problem";

/*
 * The API names each kind of failure with a problem type such as
 * "urn:verve:problem:leave-overlap". People never see those names: each one
 * has a headline here, and the API's own detail (written for people, and
 * specific to the case) goes underneath when there is one.
 */

export interface ProblemMessage {
  title: string;
  detail: string;
}

const PREFIX = "urn:verve:problem:";

const MESSAGES: Record<string, ProblemMessage> = {
  "insufficient-balance": {
    title: "Not enough leave left",
    detail: "Your balance, less requests still waiting for a decision, does not cover these days.",
  },
  "leave-overlap": {
    title: "You already have leave then",
    detail: "These dates overlap another request of yours that is waiting or approved.",
  },
  "leave-not-cancellable": {
    title: "This leave can no longer be changed that way",
    detail: "It has been decided, has started or is already over.",
  },
  "approval-not-yours": {
    title: "This decision is not yours to take",
    detail: "It waits for someone else now.",
  },
  "approval-decided": {
    title: "Already decided",
    detail: "Someone took a decision on this while you were looking at it.",
  },
  "already-clocked-in": {
    title: "You are already clocked in",
    detail: "You clocked in earlier today.",
  },
  "not-clocked-in": {
    title: "You are not clocked in",
    detail: "Clock in first, or you have already clocked out today.",
  },
  "payroll-run-exists": {
    title: "There is already a run for that month",
    detail: "Each month has one payroll run. Open the existing one instead.",
  },
  "period-not-open": {
    title: "Payroll is not open for that month",
    detail: "Runs can be created for the current or the previous month only.",
  },
  "no-rules-for-period": {
    title: "No payroll rules cover that month",
    detail: "Pay can be computed only for a financial year with a verified rules file.",
  },
  "payroll-run-state": {
    title: "The run has moved on",
    detail: "Its status changed, so that step is not available now. Reload to see where it stands.",
  },
  "open-anomalies": {
    title: "Some checks still need a look",
    detail: "Fix or accept the run's high-severity anomalies first.",
  },
  "rules-changed": {
    title: "The payroll rules have changed",
    detail: "The run was computed under an earlier rules file. Compute it again before going on.",
  },
  "four-eyes": {
    title: "Someone else must finalize this run",
    detail: "The person who computed or submitted a run cannot also finalize it.",
  },
  "anomaly-not-open": {
    title: "This anomaly is already settled",
    detail: "It was accepted or fixed while you were looking.",
  },
  "record-final": {
    title: "This record is final",
    detail: "Finalized payroll records cannot be changed.",
  },
  "structure-invalid": {
    title: "That salary structure does not add up",
    detail: "Basic and allowances must fit inside the CTC.",
  },
  "compensation-date": {
    title: "Choose another date for this pay change",
    detail: "It must be on or after the joining date, and no earlier than the first day of last month.",
  },
  "bank-change-pending": {
    title: "A bank change is already waiting",
    detail: "HR has to decide it, or you can cancel it, before you ask for another.",
  },
  "unknown-grade": {
    title: "That grade is not on the ladder",
    detail: "Choose one of the company's grades.",
  },
  "cycle-state": {
    title: "The review cycle has moved on",
    detail: "Its status changed, so that step is not available now.",
  },
  "review-state": {
    title: "This review has moved on",
    detail: "The self review comes first, and a submitted review cannot be changed.",
  },
  "not-your-review": {
    title: "This review is not yours to write",
    detail: "Only the person being reviewed writes the self review.",
  },
  "ninebox-out-of-scope": {
    title: "This person is outside your calibration",
    detail: "You can place people in your own team, and never yourself.",
  },
  "announcement-state": {
    title: "The announcement has moved on",
    detail: "Its status changed, so that step is not available now. A published post keeps its audience and priority.",
  },
  "audience-invalid": {
    title: "That audience does not exist",
    detail: "Choose departments or locations from the list.",
  },
  "publish-in-past": {
    title: "Pick a later time",
    detail: "A scheduled post must go out at least a minute from now.",
  },
  "file-too-large": {
    title: "That file is too large",
    detail: "Choose a smaller file and try again.",
  },
  "payload-too-large": {
    title: "Too much to send at once",
    detail: "The upload is larger than Verve accepts. Choose a smaller file and try again.",
  },
  "unsupported-file-type": {
    title: "That kind of file is not accepted",
    detail: "Choose a PDF, or a Word document saved as .docx without a password.",
  },
  "empty-file": {
    title: "That file is empty",
    detail: "Choose the file again, or another one.",
  },
  "sandbox-email": {
    title: "Use an address at example.com",
    detail: "This is a demo company: applications take made-up addresses only, such as name@example.com.",
  },
  "hiring-manager-invalid": {
    title: "Choose another hiring manager",
    detail: "The hiring manager must be an active employee who signs in as a manager, HR or an admin.",
  },
  "grade-band-invalid": {
    title: "That grade is outside the range",
    detail: "A job's lowest grade must rank at or below its highest, and an offer's grade must fall within the job's range.",
  },
  "requisition-state": {
    title: "The job has moved on",
    detail: "Its status changed, so that step is not available now. Reload to see where it stands.",
  },
  "open-applications": {
    title: "Candidates are still in the pipeline",
    detail: "Close their applications first, or close the job and reject everyone still in it.",
  },
  "requisition-filled": {
    title: "This job is already filled",
    detail: "Every opening has someone hired for it.",
  },
  "application-stage": {
    title: "Not possible at this stage",
    detail: "The application's stage does not allow this. Reload to see where it stands.",
  },
  "reason-required": {
    title: "Choose a reason",
    detail: "Rejecting or withdrawing a candidate needs a reason from the matching list, and Other needs a note.",
  },
  "offer-live": {
    title: "An offer is still open",
    detail: "Withdraw the offer before moving or closing this application.",
  },
  "already-applied": {
    title: "Already applied for this job",
    detail: "This candidate has an application for this job. Open that one instead.",
  },
  "already-hired": {
    title: "Already hired",
    detail: "Someone completed this hire first. The new person is in People.",
  },
  "interview-slot": {
    title: "Choose another time",
    detail: "An interview starts in the future, ends after it starts and lasts at most 4 hours.",
  },
  "panel-invalid": {
    title: "Check the interview panel",
    detail: "A panel has one to five people who still work here, and anyone who has submitted a scorecard stays on it.",
  },
  "interview-state": {
    title: "This interview has moved on",
    detail: "It is completed or cancelled, or the application no longer takes interviews.",
  },
  "not-on-panel": {
    title: "You are not on this panel",
    detail: "Only the interview's panel submits scorecards for it.",
  },
  "scorecard-exists": {
    title: "Your scorecard is already in",
    detail: "A submitted scorecard is final. To correct it, send HR a note.",
  },
  "offer-template-invalid": {
    title: "That offer template cannot be used",
    detail: "It names a field the letter cannot fill in. Choose another template.",
  },
  "offer-state": {
    title: "The offer has moved on",
    detail: "Its status changed, so that step is not available now. A sent letter never changes.",
  },
  "offer-exists": {
    title: "There is already an offer",
    detail: "This application has an offer in progress. Withdraw it before making another.",
  },
  "offer-not-accepted": {
    title: "The offer is not accepted yet",
    detail: "Record the candidate's acceptance before hiring.",
  },
  "not-your-task": {
    title: "This task is not yours",
    detail: "The person or group it is assigned to, HR or an admin can change it.",
  },
  "task-state": {
    title: "This task has moved on",
    detail: "Its status changed, or the system completes it on its own.",
  },
  "template-exists": {
    title: "That template already exists",
    detail: "Each kind of checklist has one template per department and employment type. Edit that one instead.",
  },
  "template-invalid": {
    title: "That task does not fit the template",
    detail: "Tasks fall due from 90 days before to 180 days after the joining or last working day, and only an offboarding template turns off access, once.",
  },
  "has-open-requisitions": {
    title: "This person still hires for a job",
    detail: "Give each of their unfinished jobs another hiring manager, then record the exit.",
  },
  "document-exists": {
    title: "That policy is already in the library",
    detail: "Another policy has the same name. Upload a new version of that one instead, or choose another name.",
  },
  "draft-exists": {
    title: "A draft is already waiting",
    detail: "This policy has a draft version. Publish or discard it first.",
  },
  "version-unchanged": {
    title: "That file is the latest version already",
    detail: "It is the same file as the policy's latest version. Choose the updated file.",
  },
  "version-state": {
    title: "This version has moved on",
    detail: "Its status changed, so that step is not available now. Reload to see where it stands.",
  },
  "not-indexed": {
    title: "This version is not ready yet",
    detail: "A version can be published once it has been read. Wait for it to finish, or upload the file again if it could not be read.",
  },
  "effective-date-invalid": {
    title: "Choose another effective date",
    detail: "A new version takes effect today or later, and after the version in force now.",
  },
  "run-active": {
    title: "Vera is still busy with this conversation",
    detail: "An answer is still coming, or a proposal waits for your decision. Let it finish, or stop it, and try again.",
  },
  "run-not-waiting": {
    title: "This proposal is no longer waiting",
    detail: "It was decided, cancelled or expired while you were looking. Reload the conversation to see where it stands.",
  },
  "run-finished": {
    title: "Vera has already finished",
    detail: "This answer has ended, so there is nothing left to stop.",
  },
  "run-not-interrupted": {
    title: "There is nothing to resume",
    detail: "This answer was not interrupted, or it has resumed already. Reload the conversation to see where it stands.",
  },
  "action-decided": {
    title: "This proposal is already decided",
    detail: "Each proposal is decided once, together with the others of the same answer. Reload the conversation to see where they stand.",
  },
  "preview-changed": {
    title: "Something changed since you looked",
    detail: "The proposal was checked again and its details are different now. Check it again before deciding.",
  },
  "action-args-invalid": {
    title: "Your edit needs another look",
    detail: "Edited details must be yours to change, and fit your balance and the calendar.",
  },
  "validation-failed": {
    title: "Some details need another look",
    detail: "Check what you entered and try again.",
  },
  conflict: {
    title: "That clashes with something else",
    detail: "Another record is in the way. Reload and try again.",
  },
  forbidden: {
    title: "This is not part of your role",
    detail: "Your role does not allow this.",
  },
  "not-found": {
    title: "It is no longer there",
    detail: "It may have been removed. Reload the page.",
  },
  "precondition-required": {
    title: "This needs a fresh copy first",
    detail: "Reload the page and try again.",
  },
  "precondition-failed": {
    title: "This changed while you were looking",
    detail: "Someone else changed it first. It has been reloaded: check it and try again.",
  },
  "session-expired": {
    title: "Your session has ended",
    detail: "Sign in again to continue.",
  },
  "upstream-unavailable": {
    title: "Verve's API is unreachable",
    detail: "Try again in a moment, or check the system status.",
  },
  offline: {
    title: "Connection lost",
    detail: "Your browser could not reach Verve. Check your connection and try again.",
  },
  "sql-rejected": {
    title: "That question could not be answered safely",
    detail: "The query written for it reads more than the analytics views allow. Try asking it another way.",
  },
  "sql-failed": {
    title: "The answer could not be worked out",
    detail: "The query written for this question did not run. Try asking it another way.",
  },
  "sql-timeout": {
    title: "That question took too long",
    detail: "Try a shorter period or fewer groups.",
  },
  "question-refused": {
    title: "That question cannot be asked here",
    detail: "Ask about the analytics views: headcount, attrition, leave, attendance, payroll totals or hiring.",
  },
  "pin-limit": {
    title: "You have pinned eight charts already",
    detail: "Unpin one from the Command Center first.",
  },
  "rubric-invalid": {
    title: "The rubric needs another look",
    detail: "A rubric has four to eight criteria, each with its own name. Drafting one needs the job's description.",
  },
  "rubric-not-editable": {
    title: "This revision can no longer change",
    detail: "It was sent for approval or already decided. Start a new revision to change the rubric.",
  },
  "rubric-draft-exists": {
    title: "A rubric is already being written",
    detail: "This job has an open draft. Edit it or send it for approval before starting another.",
  },
  "rubric-not-approved": {
    title: "The rubric is not approved yet",
    detail: "Screening uses an approved rubric only. Send the draft for approval first.",
  },
  "screening-in-progress": {
    title: "A screening is already running",
    detail: "Wait for it to finish, then screen again.",
  },
  "nothing-to-screen": {
    title: "Nobody is waiting to be screened",
    detail: "None of this job's open applications has a resume that could be read.",
  },
  "fairness-audit-in-progress": {
    title: "An audit is already running",
    detail: "Wait for it to finish before starting another.",
  },
  "not-enough-screenings": {
    title: "Not enough screened resumes",
    detail: "An audit needs at least three finished screenings for this job.",
  },
  "token-limit": {
    title: "You have 10 active tokens",
    detail: "Revoke one you no longer use before creating another.",
  },
  "token-name-taken": {
    title: "You already have a token with that name",
    detail: "Pick another name, or revoke the old token first.",
  },
  "scope-not-available": {
    title: "That scope is not open to your role",
    detail: "Untick it: your role has no tools it would open.",
  },
};

/** "leave-overlap" for "urn:verve:problem:leave-overlap"; null for other kinds of type. */
export function problemSlug(type: string): string | null {
  return type.startsWith(PREFIX) ? type.slice(PREFIX.length) : null;
}

/** True when `error` is the API's problem of the kind `slug`. */
export function isProblemOf(error: unknown, slug: string): boolean {
  return error instanceof ProblemError && problemSlug(error.problem.type) === slug;
}

/**
 * A problem in plain words: a headline for its kind, and the most specific
 * explanation available. Field errors of a validation failure are listed.
 */
export function describeProblem(problem: Problem): ProblemMessage {
  const known = MESSAGES[problemSlug(problem.type) ?? ""];
  const fieldDetails = (problem.errors ?? []).map((error) => error.detail).filter(Boolean);
  const detail = fieldDetails.length > 0 ? fieldDetails.join(" ") : problem.detail || known?.detail || "Try again in a moment.";
  return { title: known?.title ?? problem.title, detail };
}

/** describeProblem() for anything a request can throw. */
export function describeFailure(error: unknown): ProblemMessage {
  if (error instanceof ProblemError) {
    return describeProblem(error.problem);
  }
  return { title: "Something went wrong", detail: "Nothing was changed. Try again in a moment." };
}
