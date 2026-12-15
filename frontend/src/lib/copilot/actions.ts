import { api } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import { unwrap } from "@/lib/api/request";
import type { CopilotActionDecision, CopilotFeedback, CopilotFeedbackIn, CopilotThreadStarted } from "@/lib/api/types";

import type { PageContext } from "./page-context";
import type { Run } from "./queries";

export type ThreadStarted = CopilotThreadStarted;
export type ActionDecision = CopilotActionDecision;
export type DecisionKind = CopilotActionDecision["decision"];
export type RunFeedback = CopilotFeedback;
export type RunFeedbackIn = CopilotFeedbackIn;
export type FeedbackTag = components["schemas"]["FeedbackTag"];

/*
 * What the asker does to a conversation: send a message (the first one
 * starts the conversation), decide on proposed changes, stop a run, resume
 * an interrupted one, and say whether a run helped. Each call throws a
 * ProblemError when the API refuses it or cannot be reached.
 */

/** The API's limits on a message. */
export const MESSAGE_MIN = 1;
export const MESSAGE_MAX = 1_000;
/** The API's limit on a decision's note. */
export const NOTE_MAX = 500;
/** The API's limits on feedback. */
export const FEEDBACK_COMMENT_MAX = 1_000;

export interface MessageInput {
  message: string;
  page: PageContext;
  /** Sent as Idempotency-Key: a retried send (or a double click) starts one run. */
  idempotencyKey: string;
}

/** Starts a conversation with its first message; the reply's run is queued. */
export async function startConversation({ message, page, idempotencyKey }: MessageInput): Promise<ThreadStarted> {
  return unwrap(
    api.POST("/copilot/threads", {
      params: { header: { "Idempotency-Key": idempotencyKey } },
      body: { message: message.trim(), page },
    }),
  );
}

/** Sends a follow-up in `threadId`; refused with `run-active` while the conversation's last run is still open. */
export async function startRun(threadId: string, { message, page, idempotencyKey }: MessageInput): Promise<Run> {
  return unwrap(
    api.POST("/copilot/threads/{thread_id}/runs", {
      params: { path: { thread_id: threadId }, header: { "Idempotency-Key": idempotencyKey } },
      body: { message: message.trim(), page },
    }),
  );
}

/** Decides on every proposed change of a run in one batch; the run then resumes. */
export async function decideActions(runId: string, decisions: ActionDecision[]): Promise<Run> {
  return unwrap(api.POST("/copilot/runs/{run_id}/decisions", { params: { path: { run_id: runId } }, body: { decisions } }));
}

/** Stops a run: one still queued or running, or one waiting for a decision (its proposals are cancelled). */
export async function cancelRun(runId: string): Promise<Run> {
  return unwrap(api.POST("/copilot/runs/{run_id}/cancel", { params: { path: { run_id: runId } } }));
}

/** Resumes an interrupted run from its last step. */
export async function resumeRun(runId: string): Promise<Run> {
  return unwrap(api.POST("/copilot/runs/{run_id}/resume", { params: { path: { run_id: runId } } }));
}

/** Records whether a finished run helped; later feedback replaces earlier feedback. */
export async function sendRunFeedback(runId: string, feedback: RunFeedbackIn): Promise<RunFeedback> {
  return unwrap(api.POST("/copilot/runs/{run_id}/feedback", { params: { path: { run_id: runId } }, body: feedback }));
}
