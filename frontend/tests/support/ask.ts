import type { QueryClient } from "@tanstack/react-query";

import type { AiUsage, ModelUsage } from "@/lib/ai/usage";
import type { Permission, Role } from "@/lib/api/types";
import type {
  AnswerCompletedEvent,
  AnswerDeltaEvent,
  AnswerWithheldEvent,
  AskEvent,
  CitationEvent,
  RetrievalEvent,
  SentenceCitation,
} from "@/lib/knowledge/ask-events";
import type { SearchExplain, StageHit } from "@/lib/knowledge/search";
import type { Viewer } from "@/lib/session/viewer";
import { systemKeys } from "@/lib/system/queries";
import type { MetaResponse } from "@/lib/system/types";

import { META } from "./fixtures";

/*
 * Fixtures for policy answers, the search playground and the AI usage card:
 * the events of an answer's stream, a fetch that streams them as the API
 * would, and the bodies of the search and usage routes.
 */

export const LEAVE_DOCUMENT = "6f1d3c2a-0b6e-4f3a-9a51-2d5c4e7b8a01";
export const LEAVE_VERSION = "6f1d3c2a-0b6e-4f3a-9a51-2d5c4e7b8a02";
export const LEAVE_CHUNK = "6f1d3c2a-0b6e-4f3a-9a51-2d5c4e7b8a03";
export const HANDBOOK_DOCUMENT = "7a2e4d3b-1c7f-4a4b-8b62-3e6d5f8c9b01";
export const HANDBOOK_VERSION = "7a2e4d3b-1c7f-4a4b-8b62-3e6d5f8c9b02";
export const HANDBOOK_CHUNK = "7a2e4d3b-1c7f-4a4b-8b62-3e6d5f8c9b03";
export const ANSWER_ID = "8b3f5e4c-2d80-4b5c-9c73-4f7e6a9d0c01";

const TS = "2026-12-10T04:30:00Z";

let seq = 0;

/** Numbers the events of one stream from 1, as the API does. */
export function resetSeq() {
  seq = 0;
}

function next() {
  seq += 1;
  return { seq, ts: TS };
}

export function retrievalEvent(overrides: Partial<RetrievalEvent> = {}): RetrievalEvent {
  return { type: "retrieval", ...next(), mode: "hybrid_reranked", degraded: [], rewritten: null, ...overrides };
}

/** Source 1, the leave policy's carry-forward passage, unless overridden. */
export function citationEvent(n = 1, overrides: Partial<CitationEvent> = {}): CitationEvent {
  return {
    type: "citation",
    ...next(),
    n,
    chunk_id: n === 1 ? LEAVE_CHUNK : HANDBOOK_CHUNK,
    version_id: n === 1 ? LEAVE_VERSION : HANDBOOK_VERSION,
    document_id: n === 1 ? LEAVE_DOCUMENT : HANDBOOK_DOCUMENT,
    doc_key: n === 1 ? "leave-policy" : "manager-handbook",
    title: n === 1 ? "Leave policy" : "Manager handbook",
    version_number: n === 1 ? 2 : 1,
    effective_from: "2026-04-01",
    section_path: n === 1 ? ["Sick leave", "Carry forward"] : ["Calibration"],
    page: null,
    snippet: n === 1 ? "Unused sick leave does not carry forward to the next year." : "Calibration huddles happen once a quarter.",
    ...overrides,
  };
}

export function sentenceCitation(n = 1, overrides: Partial<SentenceCitation> = {}): SentenceCitation {
  return { n, quote: n === 1 ? "Unused sick leave lapses at the end of the year." : "Huddles are held each quarter.", highlight: { start: 120, end: 168 }, ...overrides };
}

export function deltaEvent(index: number, text: string, citations: SentenceCitation[] = [sentenceCitation(1)]): AnswerDeltaEvent {
  return { type: "answer.delta", ...next(), index, text, citations };
}

export function withheldEvent(index: number, reason: AnswerWithheldEvent["reason"] = "low_support"): AnswerWithheldEvent {
  return { type: "answer.withheld", ...next(), index, reason };
}

export function completedEvent(overrides: Partial<AnswerCompletedEvent> = {}): AnswerCompletedEvent {
  return {
    type: "answer.completed",
    ...next(),
    answer_id: ANSWER_ID,
    abstained: false,
    abstain_reason: null,
    message: null,
    withheld: 0,
    degraded: [],
    retrieval_mode: "hybrid_reranked",
    model: "openai/gpt-oss-120b",
    latency_ms: 1840,
    first_sentence_ms: 620,
    ...overrides,
  };
}

export const ABSTENTION = "I can't find that in the documents you can access. If you think a policy should cover it, ask your HR partner.";

/** A cited answer of two sentences about carrying sick leave forward. */
export function answeredStream(): AskEvent[] {
  resetSeq();
  return [
    retrievalEvent(),
    citationEvent(1),
    deltaEvent(0, "Unused sick leave does not carry forward [1]."),
    deltaEvent(1, "It lapses at the end of the leave year [1]."),
    completedEvent(),
  ];
}

/** The abstention: no source, no sentence. */
export function abstainedStream(): AskEvent[] {
  resetSeq();
  return [retrievalEvent(), completedEvent({ abstained: true, abstain_reason: "low_score", message: ABSTENTION, model: null, first_sentence_ms: null })];
}

/** An event as the API writes it on the stream. */
export function frame(event: AskEvent): string {
  return `event: ${event.type}\nid: ${event.seq}\ndata: ${JSON.stringify(event)}\n\n`;
}

/** The stream's whole text. */
export function streamText(events: readonly AskEvent[]): string {
  return events.map(frame).join("");
}

/** `text` cut into pieces of `size` characters, to feed a stream at awkward boundaries. */
export function piecesOf(text: string, size: number): string[] {
  const pieces: string[] = [];
  for (let start = 0; start < text.length; start += size) {
    pieces.push(text.slice(start, start + size));
  }
  return pieces;
}

/** A stream the test writes to; aborting the request fails it, as a real fetch does. */
export interface OpenStream {
  response: Response;
  send: (text: string) => void;
  sendEvents: (events: readonly AskEvent[]) => void;
  end: () => void;
}

export function openStream(signal?: AbortSignal | null): OpenStream {
  const encoder = new TextEncoder();
  let controller!: ReadableStreamDefaultController<Uint8Array>;
  let closed = false;
  const body = new ReadableStream<Uint8Array>({
    start(streamController) {
      controller = streamController;
    },
  });
  signal?.addEventListener("abort", () => {
    if (!closed) {
      closed = true;
      controller.error(new DOMException("Aborted", "AbortError"));
    }
  });
  return {
    response: new Response(body, { status: 200, headers: { "content-type": "text/event-stream; charset=utf-8" } }),
    send: (text) => {
      if (!closed) {
        controller.enqueue(encoder.encode(text));
      }
    },
    sendEvents: (events) => {
      if (!closed) {
        controller.enqueue(encoder.encode(streamText(events)));
      }
    },
    end: () => {
      if (!closed) {
        closed = true;
        controller.close();
      }
    },
  };
}

/** A finished stream of `events`, sent in pieces of `size` bytes' worth of text. */
export function streamResponse(events: readonly AskEvent[], size = Number.POSITIVE_INFINITY): Response {
  const stream = openStream();
  for (const piece of Number.isFinite(size) ? piecesOf(streamText(events), size) : [streamText(events)]) {
    stream.send(piece);
  }
  stream.end();
  return stream.response;
}

/** A problem answer with an optional Retry-After. */
export function problemAnswer(status: number, slug: string, retryAfter?: string): Response {
  const headers = new Headers({ "content-type": "application/problem+json" });
  if (retryAfter !== undefined) {
    headers.set("retry-after", retryAfter);
  }
  const title = status === 429 ? "Too many requests" : status === 422 ? "Invalid request" : slug;
  return new Response(JSON.stringify({ type: `urn:verve:problem:${slug}`, title, status, detail: `The API refused this in a test (${slug}).` }), { status, headers });
}

/** A request the browser made, as the test sees it. */
export interface SentRequest {
  url: string;
  init: RequestInit;
}

/** A stand-in for the browser's fetch: each call gets `answer`'s response and is kept. */
export function fakeFetch(answer: (url: string, init: RequestInit) => Response | Promise<Response>) {
  const sent: SentRequest[] = [];
  const fetch = async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
    sent.push({ url, init });
    return answer(url, init);
  };
  return { fetch: fetch as typeof globalThis.fetch, sent };
}

/** The headers of a request as a plain record. */
export function headersOf(init: RequestInit): Record<string, string> {
  return Object.fromEntries(new Headers(init.headers).entries());
}

/* Viewers and the query cache. */

/** A viewer whose role allows `permissions`. */
export function knowledgeViewer(role: Role, permissions: Permission[] = ["directory.read"]): Viewer {
  return { userId: `user-${role}`, email: `${role}@example.com`, role, permissions, employee: null };
}

/** The API's description with `mode` as its model mode, already in the cache. */
export function withMeta(client: QueryClient, mode: MetaResponse["ai"]["mode"] = "live"): QueryClient {
  client.setQueryData(systemKeys.meta(), { ...META, ai: { ...META.ai, mode } });
  return client;
}

/* The search playground. */

export function stageHit(chunk: string, rank: number, score: number, overrides: Partial<StageHit> = {}): StageHit {
  return {
    chunk_id: chunk,
    version_id: LEAVE_VERSION,
    document_id: LEAVE_DOCUMENT,
    doc_key: "leave-policy",
    title: "Leave policy",
    version_number: 2,
    section_path: ["Sick leave"],
    rank,
    score,
    capped: false,
    snippet: `Passage ${chunk} of the leave policy.`,
    ...overrides,
  };
}

/**
 * A search where the reranker put c1, c2, c3, c4, c5, c6 in that order and
 * c3 was passed over for the section cap, so the final five are c1, c2, c4,
 * c5, c6.
 */
export function searchExplain(overrides: Partial<SearchExplain> = {}): SearchExplain {
  const reranked = ["c1", "c2", "c3", "c4", "c5", "c6", "c7"].map((chunk, index) => stageHit(chunk, index + 1, 0.95 - index * 0.1, { capped: chunk === "c3" }));
  return {
    question: "Can I carry forward unused sick leave?",
    mode: "hybrid_reranked",
    vector: [stageHit("c2", 1, 0.82), stageHit("c1", 2, 0.79), stageHit("c9", 3, 0.61)],
    keyword: [stageHit("c1", 1, 0.31), stageHit("c3", 2, 0.12)],
    fused: [stageHit("c1", 1, 0.0325), stageHit("c2", 2, 0.0161), stageHit("c3", 3, 0.0159)],
    reranked,
    selected: [reranked[0], reranked[1], reranked[3], reranked[4], reranked[5]].filter((hit) => hit !== undefined),
    abstention: { abstain: false, reason: null, top_score: 0.95, threshold: 0.05, source: "provisional" },
    degraded: [],
    embedding_model: "@cf/baai/bge-small-en-v1.5",
    reranker_model: "@cf/baai/bge-reranker-base",
    timings_ms: { vector: 42, keyword: 11, fuse: 1, rerank: 230, total: 290 },
    ...overrides,
  };
}

/* The AI usage card. */

export function modelUsage(model: string, overrides: Partial<ModelUsage> = {}): ModelUsage {
  return {
    model,
    provider: "groq",
    tiers: ["strong"],
    limits: { rpm: 30, rpd: 1000, tpm: 8000, tpd: 200000 },
    limits_source: "research 2026-12-09",
    requests: 312,
    tokens_in: 41000,
    tokens_out: 9000,
    by_class: { interactive: 300, background: 10, eval: 2 },
    rate_limited: 1,
    failovers: 2,
    errors: 0,
    p50_ms: 820,
    p95_ms: 2140,
    replayed: 0,
    minute: { requests_left: 28, tokens_left: 7400 },
    breaker: "closed",
    ...overrides,
  };
}

export function aiUsage(overrides: Partial<AiUsage> = {}): AiUsage {
  return {
    day: "2026-12-10",
    mode: "live",
    record_source: "live",
    models: [
      modelUsage("openai/gpt-oss-120b"),
      modelUsage("qwen/qwen3.8-27b", { tiers: ["fast", "strong"], requests: 700, tokens_in: 150000, tokens_out: 20000, breaker: "half_open", minute: null }),
      modelUsage("@cf/baai/bge-small-en-v1.5", {
        provider: "workers_ai",
        tiers: ["embed"],
        limits: { rpm: 3000 },
        requests: 40,
        tokens_in: 900,
        tokens_out: 0,
        p50_ms: 95,
        p95_ms: 180,
        minute: null,
      }),
    ],
    neurons: { limit: 10000, used: 6500, by_class: { interactive: 3000, background: 3000, eval: 500 }, interactive_reserve: 0.4 },
    cost_equivalent_usd: 0.0123,
    ...overrides,
  };
}
