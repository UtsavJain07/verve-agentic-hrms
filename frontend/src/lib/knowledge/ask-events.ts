import type { components } from "@/lib/api/schema";
import type { SseMessage } from "@/lib/notifications/sse-parser";
import { z } from "@/lib/zod";

type Schemas = components["schemas"];

/*
 * The events of a policy answer's stream (POST /knowledge/ask), checked with
 * a schema before anything reads them. They come in this order:
 *
 *   retrieval          how the passages were found, and what was worked around
 *   citation           one per numbered source, before any text
 *   answer.delta       one per sentence that passed its checks
 *   answer.withheld    one per sentence that did not
 *   answer.completed   always last: how the answer ended
 *
 * Each event's JSON repeats its type and carries its number in the response
 * (`seq`) and when it was sent (`ts`). An event of a type this list does not
 * know, or one whose data does not fit its schema, is ignored.
 */

export const RETRIEVAL_MODES = ["hybrid_reranked", "hybrid_fused", "keyword_reranked", "keyword_only", "none"] as const satisfies readonly Schemas["RetrievalMode"][];
export type RetrievalMode = Schemas["RetrievalMode"];

/** Something that did not work as usual while answering, and was worked around. */
export const DEGRADATIONS = [
  "embeddings_unavailable",
  "reranker_unavailable",
  "llm_unavailable",
  "quota_exhausted",
  "budget_exceeded",
  "grounding_lexical",
] as const satisfies readonly Schemas["Degradation"][];
export type Degradation = Schemas["Degradation"];

/** Why a question got no answer: nothing found, nothing close enough, or nothing that held up. */
export const ABSTAIN_REASONS = ["low_score", "no_results", "not_covered"] as const satisfies readonly Schemas["AbstainReason"][];
export type AbstainReason = Schemas["AbstainReason"];

/** Why a sentence was withheld: no citation, a citation of no source, a number its sources lack, or too little support. */
export const WITHHELD_REASONS = ["no_citation", "unknown_citation", "number_not_found", "low_support", "leakage", "secrets"] as const satisfies readonly Schemas["WithheldReason"][];
export type WithheldReason = Schemas["WithheldReason"];

const sequenced = {
  seq: z.number().int().min(1),
  ts: z.string(),
};

export const retrievalEventSchema = z.object({
  type: z.literal("retrieval"),
  ...sequenced,
  mode: z.enum(RETRIEVAL_MODES),
  degraded: z.array(z.enum(DEGRADATIONS)),
  /** The question as it was searched for, when a follow-up was rewritten to stand on its own. */
  rewritten: z.string().nullable(),
}) satisfies z.ZodType<Schemas["RetrievalEvent"]>;

export const citationEventSchema = z.object({
  type: z.literal("citation"),
  ...sequenced,
  n: z.number().int().min(1),
  chunk_id: z.string(),
  version_id: z.string(),
  document_id: z.string(),
  doc_key: z.string(),
  title: z.string(),
  version_number: z.number().int().min(1),
  effective_from: z.string(),
  section_path: z.array(z.string()),
  page: z.number().int().nullable(),
  snippet: z.string(),
}) satisfies z.ZodType<Schemas["CitationEvent"]>;

export const highlightSchema = z.object({
  start: z.number().int().min(0),
  end: z.number().int().min(0),
}) satisfies z.ZodType<Schemas["Highlight"]>;

export const sentenceCitationSchema = z.object({
  n: z.number().int().min(1),
  /** The sentence of that source that supports this one: what the citation's popover quotes. */
  quote: z.string(),
  highlight: highlightSchema.nullable(),
}) satisfies z.ZodType<Schemas["SentenceCitation"]>;

export const answerDeltaEventSchema = z.object({
  type: z.literal("answer.delta"),
  ...sequenced,
  index: z.number().int().min(0),
  text: z.string(),
  citations: z.array(sentenceCitationSchema),
}) satisfies z.ZodType<Schemas["AnswerDeltaEvent"]>;

export const answerWithheldEventSchema = z.object({
  type: z.literal("answer.withheld"),
  ...sequenced,
  index: z.number().int().min(0),
  reason: z.enum(WITHHELD_REASONS),
}) satisfies z.ZodType<Schemas["AnswerWithheldEvent"]>;

export const answerCompletedEventSchema = z.object({
  type: z.literal("answer.completed"),
  ...sequenced,
  answer_id: z.string(),
  abstained: z.boolean(),
  abstain_reason: z.enum(ABSTAIN_REASONS).nullable(),
  /** What the page shows beside the answer: the abstention, or why no answer could be written. */
  message: z.string().nullable(),
  withheld: z.number().int().min(0),
  degraded: z.array(z.enum(DEGRADATIONS)),
  retrieval_mode: z.enum(RETRIEVAL_MODES),
  model: z.string().nullable(),
  latency_ms: z.number().min(0),
  first_sentence_ms: z.number().min(0).nullable(),
}) satisfies z.ZodType<Schemas["AnswerCompletedEvent"]>;

/* The events as the API declares them; each schema above is checked against its type. */
export type RetrievalEvent = Schemas["RetrievalEvent"];
export type CitationEvent = Schemas["CitationEvent"];
export type Highlight = Schemas["Highlight"];
export type SentenceCitation = Schemas["SentenceCitation"];
export type AnswerDeltaEvent = Schemas["AnswerDeltaEvent"];
export type AnswerWithheldEvent = Schemas["AnswerWithheldEvent"];
export type AnswerCompletedEvent = Schemas["AnswerCompletedEvent"];
export type AskEvent = Schemas["AskEvent"];
export type AskEventType = AskEvent["type"];

const SCHEMAS: { readonly [Type in AskEventType]: z.ZodType<Extract<AskEvent, { type: Type }>> } = {
  retrieval: retrievalEventSchema,
  citation: citationEventSchema,
  "answer.delta": answerDeltaEventSchema,
  "answer.withheld": answerWithheldEventSchema,
  "answer.completed": answerCompletedEventSchema,
};

function isAskEventType(value: string): value is AskEventType {
  return Object.hasOwn(SCHEMAS, value);
}

/**
 * The event in one message of the stream, or null when it is not one this
 * page knows: an unknown type, data that is not JSON, or JSON of the wrong
 * shape. The `event:` field names the type; a message without one is read
 * by the type its JSON gives.
 */
export function parseAskEvent(message: SseMessage): AskEvent | null {
  let data: unknown;
  try {
    data = JSON.parse(message.data);
  } catch {
    return null;
  }
  const declared = typeof data === "object" && data !== null && "type" in data && typeof data.type === "string" ? data.type : null;
  const type = message.event === "message" ? declared : message.event;
  if (type === null || !isAskEventType(type) || (declared !== null && declared !== type)) {
    return null;
  }
  const result = SCHEMAS[type].safeParse(data);
  return result.success ? result.data : null;
}
