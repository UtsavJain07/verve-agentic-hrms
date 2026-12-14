import { isFinished, runningStage, STATUS_ORDER, type IngestSnapshot, type Stage } from "./pipeline";

/*
 * The pipeline's stages play one after another, each on screen for at least
 * MIN_DWELL_MS, so a small file read in a blink still shows Parse, Chunk,
 * Embed and Index in turn. Updates arrive from the live connection and from
 * polling, in any order and at any pace; this queue keeps the ones that move
 * the reading on, fills in a stage an update skipped, and drops answers
 * older than what is already known. It is plain data, so the timing can be
 * tested without a browser.
 */

export const MIN_DWELL_MS = 450;

/** A moment of the reading to show, and for a failure the stage it stopped at. */
export interface QueuedStep {
  snapshot: IngestSnapshot;
  failedAt: Stage | null;
}

export interface StageQueue {
  /** What is on screen now. */
  shown: QueuedStep | null;
  /** When it went on screen, in milliseconds. */
  shownAt: number;
  /** What follows, oldest first. */
  pending: readonly QueuedStep[];
}

export const EMPTY_QUEUE: StageQueue = { shown: null, shownAt: 0, pending: [] };

function rank(snapshot: IngestSnapshot): number {
  return STATUS_ORDER.indexOf(snapshot.status);
}

/** The newest step known: the last one waiting, or the one on screen. */
function latest(queue: StageQueue): QueuedStep | null {
  return queue.pending.at(-1) ?? queue.shown;
}

/** Whether two updates say the same thing (polling repeats itself between changes). */
export function sameSnapshot(a: IngestSnapshot, b: IngestSnapshot): boolean {
  const counts = Object.keys(a.counts) as (keyof IngestSnapshot["counts"])[];
  return (
    a.status === b.status &&
    a.error === b.error &&
    a.pages === b.pages &&
    a.chunkCount === b.chunkCount &&
    a.embeddedCount === b.embeddedCount &&
    counts.every((name) => a.counts[name] === b.counts[name])
  );
}

/** The queue with its newest step's counts replaced by fresher ones of the same status. */
function refreshLatest(queue: StageQueue, snapshot: IngestSnapshot): StageQueue {
  if (queue.pending.length === 0) {
    return queue.shown === null ? queue : { ...queue, shown: { ...queue.shown, snapshot } };
  }
  const pending = [...queue.pending];
  const last = pending.pop();
  return last === undefined ? queue : { ...queue, pending: [...pending, { ...last, snapshot }] };
}

/**
 * Steps for the stages an update skipped: the statuses after `from` and
 * before `to`, each with `to`'s counts. A failure straight from the queue
 * still plays Parse first, the stage reading fails in.
 */
function skipped(from: IngestSnapshot, to: IngestSnapshot): QueuedStep[] {
  const start = rank(from) + 1;
  const end = to.status === "failed" ? Math.max(start, STATUS_ORDER.indexOf("parsing") + 1) : rank(to);
  return STATUS_ORDER.slice(start, end).map((status) => ({ snapshot: { ...to, status, error: null }, failedAt: null }));
}

/**
 * Takes in an update at time `now`. The first one goes on screen at once;
 * later ones wait their turn behind what is already queued.
 */
export function receive(queue: StageQueue, snapshot: IngestSnapshot, now: number): StageQueue {
  const last = latest(queue);
  if (last === null) {
    return { shown: { snapshot, failedAt: null }, shownAt: now, pending: [] };
  }
  const known = last.snapshot;
  if (snapshot.status === known.status) {
    // The same stage, perhaps further along (more passages embedded, say): no new stage to play.
    return sameSnapshot(known, snapshot) ? queue : refreshLatest(queue, snapshot);
  }
  if (isFinished(known.status)) {
    // Nothing follows the end; this is an answer older than it.
    return queue;
  }
  if (snapshot.status !== "failed" && rank(snapshot) < rank(known)) {
    return queue;
  }
  const between = skipped(known, snapshot);
  const before = between.at(-1)?.snapshot ?? known;
  const failedAt = snapshot.status === "failed" ? (runningStage(before.status) ?? "parse") : null;
  return { ...queue, pending: [...queue.pending, ...between, { snapshot, failedAt }] };
}

/** When the next step may go on screen, or null when nothing is waiting. */
export function nextChangeAt(queue: StageQueue): number | null {
  return queue.pending.length === 0 ? null : queue.shownAt + MIN_DWELL_MS;
}

/** Puts the next step on screen once the current one has had its time; otherwise changes nothing. */
export function advance(queue: StageQueue, now: number): StageQueue {
  const [next, ...rest] = queue.pending;
  if (next === undefined || now - queue.shownAt < MIN_DWELL_MS) {
    return queue;
  }
  return { shown: next, shownAt: now, pending: rest };
}
