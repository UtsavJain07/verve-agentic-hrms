import type { components } from "@/lib/api/schema";
import type { CopilotRunEvent } from "@/lib/api/types";
import { chartSpecSchema, resultCellSchema, resultColumnSchema } from "@/lib/charts/spec";
import type { SseMessage } from "@/lib/notifications/sse-parser";
import { z } from "@/lib/zod";

type Schemas = components["schemas"];

/*
 * The events of a run's stream (GET /copilot/runs/{run_id}/events), checked
 * with a schema before anything reads them. A run tells its story in them:
 *
 *   run.queued          waiting for a free slot (again when its place moves)
 *   run.started         running, or running again after a pause
 *   node.started/…      each step of the graph, and what it spent
 *   tool.called/…       each tool call, and what it gave back
 *   citation            a numbered source the answer may cite
 *   chart               an analytics answer's chart, with its SQL and rows
 *   answer.delta        one sentence that passed its checks
 *   guard.flagged       a check failed, and what Vera did about it
 *   approval.required   proposed changes wait for the asker's decision
 *   action.executed     an approved change was carried out (or failed)
 *   degraded            no model could be reached: links to do it by hand
 *   run.completed, run.failed, run.cancelled, run.interrupted   always last
 *
 * Every event carries its type, its number in the run (`seq`, from 1) and
 * when it was recorded (`ts`). An event of a type this list does not know, or
 * whose data does not fit its schema, is ignored.
 */

export const RUN_STATUSES = [
  "queued",
  "running",
  "waiting_approval",
  "completed",
  "failed",
  "interrupted",
  "cancelled",
] as const satisfies readonly Schemas["RunStatus"][];
export type RunStatus = Schemas["RunStatus"];

export const RUN_OUTCOMES = ["answered", "executed", "rejected", "partial", "degraded", "refused", "expired"] as const satisfies readonly Schemas["RunOutcome"][];
export type RunOutcome = Schemas["RunOutcome"];

export const ACTION_STATUSES = [
  "proposed",
  "approved",
  "rejected",
  "expired",
  "cancelled",
  "executed",
  "failed",
] as const satisfies readonly Schemas["ActionStatus"][];
export type ActionStatus = Schemas["ActionStatus"];

export const RISKS = ["low", "medium", "high"] as const satisfies readonly Schemas["Risk"][];
export type Risk = Schemas["Risk"];

export const NODE_NAMES = [
  "load_context",
  "guard_in",
  "route",
  "respond_direct",
  "plan",
  "specialist",
  "knowledge",
  "synthesize",
  "verify",
  "stage_proposals",
  "approval_gate",
  "execute",
  "confirm",
  "degraded",
  "refuse_safely",
] as const satisfies readonly Schemas["NodeName"][];
export type NodeName = Schemas["NodeName"];

export const SPECIALISTS = ["people", "time", "payroll", "recruiting", "knowledge", "analytics"] as const satisfies readonly Schemas["Specialist"][];
export type Specialist = Schemas["Specialist"];

const ROUTE_KINDS = ["direct", "single", "multi"] as const satisfies readonly Schemas["RouteKind"][];
const PURPOSES = [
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
] as const satisfies readonly Schemas["Purpose"][];
const GUARD_CHECKS = [
  "input",
  "numbers",
  "citations",
  "scope",
  "support",
  "leakage",
  "secrets",
  "tool_scope",
  "safety",
] as const satisfies readonly Schemas["GuardCheck"][];
const GUARD_ACTIONS = ["flag", "regenerate", "fallback", "block"] as const satisfies readonly Schemas["GuardAction"][];
const SOURCE_KINDS = ["tool", "passage"] as const satisfies readonly Schemas["SourceKind"][];
const NOTICE_KINDS = ["partial", "degraded"] as const satisfies readonly Schemas["NoticeKind"][];
const FEEDBACK_RATINGS = ["up", "down"] as const satisfies readonly Schemas["FeedbackRating"][];
const INTERRUPT_REASONS = ["lease_expired"] as const satisfies readonly Schemas["InterruptReason"][];

/* What the events carry. */

export const runUsageSchema = z.object({
  calls: z.number().int().min(0).default(0),
  tokens_in: z.number().int().min(0).default(0),
  tokens_out: z.number().int().min(0).default(0),
  active_ms: z.number().int().min(0).default(0),
  budget_calls: z.number().int().min(0).default(0),
  budget_tokens: z.number().int().min(0).default(0),
}) satisfies z.ZodType<Schemas["RunUsage"]>;

export const routeSchema = z.object({
  route: z.enum(ROUTE_KINDS),
  intent: z.string(),
  needs_plan: z.boolean().default(false),
  specialists: z.array(z.enum(SPECIALISTS)).optional(),
  standalone_question: z.string(),
}) satisfies z.ZodType<Schemas["Route"]>;

export const callInfoSchema = z.object({
  purpose: z.enum(PURPOSES),
  model: z.string(),
  prompt_id: z.string().nullable(),
  prompt_version: z.number().int().nullable(),
  tokens_in: z.number().int().min(0),
  tokens_out: z.number().int().min(0),
  ms: z.number().int().min(0),
  cassette: z.string().nullish(),
}) satisfies z.ZodType<Schemas["CallInfo"]>;

export const previewRowSchema = z.object({
  label: z.string(),
  before: z.string().nullish(),
  after: z.string(),
}) satisfies z.ZodType<Schemas["PreviewRow"]>;

export const actionPreviewSchema = z.object({
  title: z.string(),
  rows: z.array(previewRowSchema).optional(),
  flags: z.array(z.string()).optional(),
  notes: z.array(z.string()).optional(),
}) satisfies z.ZodType<Schemas["ActionPreview"]>;

export const actionResultSchema = z.object({
  action_id: z.string(),
  tool: z.string(),
  ok: z.boolean(),
  code: z.string().nullish(),
  status: z.string().nullish(),
  link: z.string().nullish(),
  detail: z.string().nullish(),
  error: z.string().nullish(),
}) satisfies z.ZodType<Schemas["ActionResult"]>;

/** An action's arguments as JSON: what an edit starts from. */
const argsSchema = z.record(z.string(), z.unknown());

export const actionCardSchema = z.object({
  id: z.string(),
  ordinal: z.number().int().min(1),
  tool: z.string(),
  summary: z.string(),
  preview: actionPreviewSchema,
  preview_sha256: z.string(),
  risk: z.enum(RISKS),
  status: z.enum(ACTION_STATUSES),
  editable: z.array(z.string()),
  expires_at: z.string(),
  result: actionResultSchema.nullish(),
  error: z.string().nullish(),
  /** The action's current arguments: the edited ones once edited, else the proposed ones. */
  args: argsSchema.default({}),
}) satisfies z.ZodType<Schemas["ActionCard"]>;

const noticeSchema = z.object({ kind: z.enum(NOTICE_KINDS), text: z.string() }) satisfies z.ZodType<Schemas["Notice"]>;
const degradedLinkSchema = z.object({ label: z.string(), href: z.string() }) satisfies z.ZodType<Schemas["DegradedLinkBody"]>;

/* The events. */

const sequenced = {
  seq: z.number().int().min(1),
  ts: z.string(),
};

const queuedSchema = z.object({
  type: z.literal("run.queued"),
  ...sequenced,
  position: z.number().int().min(1),
  wait_seconds: z.number().int().min(0),
}) satisfies z.ZodType<Schemas["RunQueuedEvent"]>;

const startedSchema = z.object({
  type: z.literal("run.started"),
  ...sequenced,
  resumed: z.boolean(),
  route: routeSchema.nullish(),
}) satisfies z.ZodType<Schemas["RunStartedEvent"]>;

const interruptedSchema = z.object({
  type: z.literal("run.interrupted"),
  ...sequenced,
  reason: z.enum(INTERRUPT_REASONS),
  resumable: z.boolean().default(true),
}) satisfies z.ZodType<Schemas["RunInterruptedEvent"]>;

const nodeStartedSchema = z.object({
  type: z.literal("node.started"),
  ...sequenced,
  node: z.enum(NODE_NAMES),
  task_id: z.string().nullish(),
  specialist: z.enum(SPECIALISTS).nullish(),
}) satisfies z.ZodType<Schemas["NodeStartedEvent"]>;

const nodeCompletedSchema = z.object({
  type: z.literal("node.completed"),
  ...sequenced,
  node: z.enum(NODE_NAMES),
  task_id: z.string().nullish(),
  ms: z.number().int().min(0),
  calls: z.array(callInfoSchema).optional(),
  outcome: z.string().nullish(),
  cached: z.boolean().default(false),
}) satisfies z.ZodType<Schemas["NodeCompletedEvent"]>;

const toolCalledSchema = z.object({
  type: z.literal("tool.called"),
  ...sequenced,
  call_id: z.string(),
  task_id: z.string(),
  tool: z.string(),
  args: argsSchema,
}) satisfies z.ZodType<Schemas["ToolCalledEvent"]>;

const toolReturnedSchema = z.object({
  type: z.literal("tool.returned"),
  ...sequenced,
  call_id: z.string(),
  ok: z.boolean(),
  summary: z.string(),
  error: z.string().nullish(),
  ms: z.number().int().min(0),
}) satisfies z.ZodType<Schemas["ToolReturnedEvent"]>;

const citationSchema = z.object({
  type: z.literal("citation"),
  ...sequenced,
  n: z.number().int().min(1),
  kind: z.enum(SOURCE_KINDS),
  title: z.string(),
  document_id: z.string().nullish(),
  version_id: z.string().nullish(),
  chunk_id: z.string().nullish(),
  quote: z.string().nullish(),
  tool: z.string().nullish(),
}) satisfies z.ZodType<Schemas["RunCitationEvent"]>;

const answerDeltaSchema = z.object({
  type: z.literal("answer.delta"),
  ...sequenced,
  index: z.number().int().min(0),
  text: z.string(),
  citations: z.array(z.number().int().min(1)).optional(),
}) satisfies z.ZodType<Schemas["RunAnswerDeltaEvent"]>;

const guardFlaggedSchema = z.object({
  type: z.literal("guard.flagged"),
  ...sequenced,
  check: z.enum(GUARD_CHECKS),
  action: z.enum(GUARD_ACTIONS),
  detail: z.string(),
}) satisfies z.ZodType<Schemas["GuardFlaggedEvent"]>;

const approvalRequiredSchema = z.object({
  type: z.literal("approval.required"),
  ...sequenced,
  actions: z.array(actionCardSchema),
}) satisfies z.ZodType<Schemas["ApprovalRequiredEvent"]>;

const actionExecutedSchema = z.object({
  type: z.literal("action.executed"),
  ...sequenced,
  action_id: z.string(),
  ok: z.boolean(),
  code: z.string().nullish(),
  status: z.string().nullish(),
  link: z.string().nullish(),
  error: z.string().nullish(),
}) satisfies z.ZodType<Schemas["ActionExecutedEvent"]>;

const completedSchema = z.object({
  type: z.literal("run.completed"),
  ...sequenced,
  outcome: z.enum(RUN_OUTCOMES),
  usage: runUsageSchema,
  notices: z.array(noticeSchema).optional(),
}) satisfies z.ZodType<Schemas["RunCompletedEvent"]>;

const failedSchema = z.object({
  type: z.literal("run.failed"),
  ...sequenced,
  code: z.string(),
  message: z.string(),
}) satisfies z.ZodType<Schemas["RunFailedEvent"]>;

const cancelledSchema = z.object({
  type: z.literal("run.cancelled"),
  ...sequenced,
}) satisfies z.ZodType<Schemas["RunCancelledEvent"]>;

/**
 * An analytics answer's chart: the question the task asked, the SQL that ran,
 * the checked spec, and the rows (at most 200) to draw it from.
 */
const chartSchema = z.object({
  type: z.literal("chart"),
  ...sequenced,
  task_id: z.string(),
  question: z.string(),
  sql: z.string(),
  chart: chartSpecSchema,
  columns: z.array(resultColumnSchema),
  rows: z.array(z.array(resultCellSchema)),
  row_count: z.number().int().min(0),
}) satisfies z.ZodType<Schemas["RunChartEvent"]>;

/** A `chart` event, as its schema reads it. */
export type RunChart = z.infer<typeof chartSchema>;

const degradedSchema = z.object({
  type: z.literal("degraded"),
  ...sequenced,
  reason: z.string(),
  links: z.array(degradedLinkSchema).optional(),
}) satisfies z.ZodType<Schemas["RunDegradedEvent"]>;

const feedbackRecordedSchema = z.object({
  type: z.literal("feedback.recorded"),
  ...sequenced,
  rating: z.enum(FEEDBACK_RATINGS),
}) satisfies z.ZodType<Schemas["FeedbackRecordedEvent"]>;

/**
 * A run's event, as the API declares it; a `chart` event as its schema here
 * reads it, so its fields are typed whatever the generated client says.
 */
export type RunEvent = Exclude<CopilotRunEvent, { type: "chart" }> | RunChart;
export type RunEventType = RunEvent["type"];
/** The event of one type. */
export type RunEventOf<Type extends RunEventType> = Extract<RunEvent, { type: Type }>;

/* One schema per type the API declares: a new type is a type error here until it has one. */
const SCHEMAS: { readonly [Type in RunEventType]: z.ZodType<RunEventOf<Type>> } = {
  "run.queued": queuedSchema,
  "run.started": startedSchema,
  "run.interrupted": interruptedSchema,
  "node.started": nodeStartedSchema,
  "node.completed": nodeCompletedSchema,
  "tool.called": toolCalledSchema,
  "tool.returned": toolReturnedSchema,
  citation: citationSchema,
  "answer.delta": answerDeltaSchema,
  "guard.flagged": guardFlaggedSchema,
  "approval.required": approvalRequiredSchema,
  "action.executed": actionExecutedSchema,
  "run.completed": completedSchema,
  "run.failed": failedSchema,
  "run.cancelled": cancelledSchema,
  chart: chartSchema,
  degraded: degradedSchema,
  "feedback.recorded": feedbackRecordedSchema,
};

export type ActionCard = Schemas["ActionCard"];
export type ActionPreview = Schemas["ActionPreview"];
export type PreviewRow = Schemas["PreviewRow"];
export type RunUsage = Schemas["RunUsage"];
export type Route = Schemas["Route"];
export type Notice = Schemas["Notice"];
export type DegradedLink = Schemas["DegradedLinkBody"];
export type FeedbackRating = Schemas["FeedbackRating"];
export type RunCitation = RunEventOf<"citation">;
export type AnswerSentence = RunEventOf<"answer.delta">;

/** After any of these the run's stream ends. */
export const TERMINAL_EVENT_TYPES: ReadonlySet<RunEventType> = new Set(["run.completed", "run.failed", "run.cancelled", "run.interrupted"]);

export function isTerminalEvent(event: RunEvent): boolean {
  return TERMINAL_EVENT_TYPES.has(event.type);
}

function isRunEventType(value: string): value is RunEventType {
  return Object.hasOwn(SCHEMAS, value);
}

/**
 * The event in one message of the stream, or null when it is not one this
 * page knows: an unknown type, data that is not JSON, or JSON of the wrong
 * shape. The `event:` field names the type; a message without one is read by
 * the type its JSON gives, and the two must agree when both are there.
 */
export function parseRunEvent(message: SseMessage): RunEvent | null {
  let data: unknown;
  try {
    data = JSON.parse(message.data);
  } catch {
    return null;
  }
  if (typeof data !== "object" || data === null || Array.isArray(data)) {
    return null;
  }
  const declared = "type" in data && typeof data.type === "string" ? data.type : null;
  const type = message.event === "message" ? declared : message.event;
  if (type === null || !isRunEventType(type) || (declared !== null && declared !== type)) {
    return null;
  }
  const result = SCHEMAS[type].safeParse({ ...data, type });
  return result.success ? result.data : null;
}
