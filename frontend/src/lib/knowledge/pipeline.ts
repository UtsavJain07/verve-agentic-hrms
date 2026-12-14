import { formatCount, passagesText } from "./labels";
import type { IngestCountsView, IngestStatus, VersionView } from "./types";

/*
 * Reading a policy's file, as four stages: Parse (the file becomes text and
 * blocks), Chunk (the text becomes passages), Embed (each passage gets a
 * vector, so search can find it by meaning) and Index (it is ready). The API
 * reports one status at a time; this module turns a status and its counts
 * into what each stage's tile shows.
 */

export const STAGES = ["parse", "chunk", "embed", "index"] as const;

export type Stage = (typeof STAGES)[number];

/**
 * "partial" is the Embed stage of a version that finished with some passages
 * still without a vector: keyword search finds them until the vectors arrive.
 */
export type StageState = "waiting" | "running" | "done" | "partial" | "failed";

/** One moment of a version's reading, as the API reports it. */
export interface IngestSnapshot {
  status: IngestStatus;
  counts: IngestCountsView;
  /** A PDF's pages; null for the other kinds of file. */
  pages: number | null;
  chunkCount: number;
  embeddedCount: number;
  /** Why it failed, when it did. */
  error: string | null;
}

export interface StageView {
  stage: Stage;
  label: string;
  state: StageState;
  /** The stage's counts in words, once there are some: "3 pages · 41 blocks". */
  detail: string | null;
  /** How long it took, once done: "0.4 s". */
  time: string | null;
}

export const STAGE_LABELS: Record<Stage, string> = { parse: "Parse", chunk: "Chunk", embed: "Embed", index: "Index" };

/** The stage each unfinished status is busy with. */
const RUNNING: Partial<Record<IngestStatus, Stage>> = { parsing: "parse", chunking: "chunk", embedding: "embed" };

/** The order statuses come in; a failure can follow any of the first four. */
export const STATUS_ORDER: readonly IngestStatus[] = ["queued", "parsing", "chunking", "embedding", "indexed"];

/** A version's reading as it stands, for the pipeline. */
export function snapshotOf(version: VersionView): IngestSnapshot {
  return {
    status: version.ingestStatus,
    counts: version.counts,
    pages: version.pages,
    chunkCount: version.chunkCount,
    embeddedCount: version.embeddedCount,
    error: version.ingestError,
  };
}

export function isFinished(status: IngestStatus): boolean {
  return status === "indexed" || status === "failed";
}

/** The stage a status is busy with, or null for "queued" and the finished ones. */
export function runningStage(status: IngestStatus): Stage | null {
  return RUNNING[status] ?? null;
}

/**
 * Where a version that failed stopped. Reading fails while the file is
 * parsed, nearly always; the counts it left say whether it got further.
 */
export function failedStageFromCounts(counts: IngestCountsView): Stage {
  if (counts.blocks === null) {
    return "parse";
  }
  return counts.chunks === null ? "chunk" : "embed";
}

/** Whether every passage of a finished version has its vector. */
export function fullyEmbedded(snapshot: IngestSnapshot): boolean {
  return snapshot.embeddedCount >= snapshot.chunkCount;
}

/** "0.4 s", "12 s", "< 0.1 s". */
export function formatDuration(ms: number | null): string | null {
  if (ms === null) {
    return null;
  }
  if (ms < 100) {
    return "< 0.1 s";
  }
  return ms < 10_000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.round(ms / 1000)} s`;
}

function stateOf(stage: Stage, snapshot: IngestSnapshot, failedAt: Stage): StageState {
  const index = STAGES.indexOf(stage);
  if (snapshot.status === "failed") {
    const failed = STAGES.indexOf(failedAt);
    return index < failed ? "done" : index === failed ? "failed" : "waiting";
  }
  if (snapshot.status === "indexed") {
    return stage === "embed" && !fullyEmbedded(snapshot) ? "partial" : "done";
  }
  const running = runningStage(snapshot.status);
  if (running === null) {
    return "waiting";
  }
  const current = STAGES.indexOf(running);
  return index < current ? "done" : index === current ? "running" : "waiting";
}

function blocksText(blocks: number): string {
  return `${formatCount(blocks)} ${blocks === 1 ? "block" : "blocks"}`;
}

function pagesText(pages: number): string {
  return `${formatCount(pages)} ${pages === 1 ? "page" : "pages"}`;
}

/** The average passage in tokens, when both counts are known. */
function averageTokens(counts: IngestCountsView): number | null {
  return counts.tokens !== null && counts.chunks !== null && counts.chunks > 0 ? Math.round(counts.tokens / counts.chunks) : null;
}

function detailOf(stage: Stage, state: StageState, snapshot: IngestSnapshot): string | null {
  if (state === "waiting") {
    return null;
  }
  if (state === "failed") {
    return snapshot.error ?? "The file could not be read.";
  }
  const { counts } = snapshot;
  switch (stage) {
    case "parse": {
      if (state === "running" || counts.blocks === null) {
        return state === "running" ? "Reading the file…" : null;
      }
      return snapshot.pages === null ? blocksText(counts.blocks) : `${pagesText(snapshot.pages)} · ${blocksText(counts.blocks)}`;
    }
    case "chunk": {
      const chunks = counts.chunks ?? (snapshot.chunkCount > 0 ? snapshot.chunkCount : null);
      if (state === "running" || chunks === null) {
        return state === "running" ? "Cutting it into passages…" : null;
      }
      const average = averageTokens(counts);
      return average === null ? passagesText(chunks) : `${passagesText(chunks)} · ${formatCount(average)} tokens on average`;
    }
    case "embed":
      return `${formatCount(snapshot.embeddedCount)} of ${formatCount(snapshot.chunkCount)} embedded`;
    case "index":
      return fullyEmbedded(snapshot) ? "Ready" : "Ready for keyword search";
  }
}

function timeOf(stage: Stage, state: StageState, counts: IngestCountsView): string | null {
  if (state !== "done" && state !== "partial") {
    return null;
  }
  const ms: Record<Stage, number | null> = { parse: counts.parseMs, chunk: counts.chunkMs, embed: counts.embedMs, index: null };
  return formatDuration(ms[stage]);
}

/**
 * What each of the four tiles shows for a moment of the reading. `failedAt`
 * names the stage a failure stopped at; without it, the counts decide.
 */
export function stageViews(snapshot: IngestSnapshot, failedAt: Stage | null = null): StageView[] {
  const failed = failedAt ?? failedStageFromCounts(snapshot.counts);
  return STAGES.map((stage) => {
    const state = stateOf(stage, snapshot, failed);
    return { stage, label: STAGE_LABELS[stage], state, detail: detailOf(stage, state, snapshot), time: timeOf(stage, state, snapshot.counts) };
  });
}

/**
 * The sentence a screen reader hears when the reading reaches `status`:
 * once per stage, never for a count that moves within one.
 */
export function stageAnnouncement(snapshot: IngestSnapshot): string {
  switch (snapshot.status) {
    case "queued":
      return "Waiting to read the file.";
    case "parsing":
      return "Parse: reading the file.";
    case "chunking":
      return "Chunk: cutting the text into passages.";
    case "embedding":
      return "Embed: turning the passages into vectors.";
    case "indexed":
      return fullyEmbedded(snapshot)
        ? `Index: ready, ${passagesText(snapshot.chunkCount)}.`
        : `Index: ready for keyword search, ${passagesText(snapshot.chunkCount)}. The rest of the embeddings follow.`;
    case "failed":
      return `Failed: ${snapshot.error ?? "the file could not be read."}`;
  }
}
