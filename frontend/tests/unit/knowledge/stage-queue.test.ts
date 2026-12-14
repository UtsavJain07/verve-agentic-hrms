import { describe, expect, it } from "vitest";

import { advance, EMPTY_QUEUE, MIN_DWELL_MS, nextChangeAt, receive, type StageQueue } from "@/lib/knowledge/stage-queue";
import type { IngestStatus } from "@/lib/knowledge/types";

import { snapshot } from "../../support/knowledge";

/** Plays the queue to the end, one step each MIN_DWELL_MS, and lists the statuses shown. */
function playOut(queue: StageQueue, from: number): IngestStatus[] {
  const shown: IngestStatus[] = [];
  let current = queue;
  let now = from;
  while (current.pending.length > 0) {
    now = nextChangeAt(current) ?? now;
    current = advance(current, now);
    shown.push(current.shown?.snapshot.status ?? "queued");
  }
  return shown;
}

describe("the stage queue", () => {
  it("shows the first update at once", () => {
    const queue = receive(EMPTY_QUEUE, snapshot("queued"), 1000);
    expect(queue.shown?.snapshot.status).toBe("queued");
    expect(queue.shownAt).toBe(1000);
    expect(queue.pending).toEqual([]);
    expect(nextChangeAt(queue)).toBeNull();
  });

  it("keeps each stage on screen for at least the minimum dwell", () => {
    let queue = receive(EMPTY_QUEUE, snapshot("parsing"), 0);
    queue = receive(queue, snapshot("chunking"), 10);
    expect(nextChangeAt(queue)).toBe(MIN_DWELL_MS);
    expect(advance(queue, MIN_DWELL_MS - 1)).toBe(queue);
    const next = advance(queue, MIN_DWELL_MS);
    expect(next.shown?.snapshot.status).toBe("chunking");
    expect(next.shownAt).toBe(MIN_DWELL_MS);
  });

  it("plays a reading that finished in a blink through every stage, one dwell each", () => {
    let queue = receive(EMPTY_QUEUE, snapshot("queued"), 0);
    queue = receive(queue, snapshot("indexed"), 5);
    expect(queue.pending.map((step) => step.snapshot.status)).toEqual(["parsing", "chunking", "embedding", "indexed"]);
    expect(playOut(queue, 0)).toEqual(["parsing", "chunking", "embedding", "indexed"]);
  });

  it("gives a skipped stage the counts of the update that skipped it", () => {
    let queue = receive(EMPTY_QUEUE, snapshot("parsing"), 0);
    const finished = snapshot("indexed");
    queue = receive(queue, finished, 5);
    const chunking = queue.pending[0]?.snapshot;
    expect(chunking?.status).toBe("chunking");
    expect(chunking?.counts).toEqual(finished.counts);
    expect(chunking?.error).toBeNull();
  });

  it("refreshes the counts of a stage in place instead of playing it again", () => {
    let queue = receive(EMPTY_QUEUE, snapshot("embedding", { embeddedCount: 3 }), 0);
    queue = receive(queue, snapshot("embedding", { embeddedCount: 9 }), 100);
    expect(queue.pending).toEqual([]);
    expect(queue.shown?.snapshot.embeddedCount).toBe(9);
    expect(queue.shownAt).toBe(0);
  });

  it("refreshes the newest waiting step, not the one on screen", () => {
    let queue = receive(EMPTY_QUEUE, snapshot("parsing"), 0);
    queue = receive(queue, snapshot("embedding", { embeddedCount: 2 }), 10);
    queue = receive(queue, snapshot("embedding", { embeddedCount: 7 }), 20);
    expect(queue.shown?.snapshot.status).toBe("parsing");
    expect(queue.pending.at(-1)?.snapshot.embeddedCount).toBe(7);
  });

  it("returns the very same queue for an update that says nothing new", () => {
    const queue = receive(EMPTY_QUEUE, snapshot("chunking"), 0);
    expect(receive(queue, snapshot("chunking"), 50)).toBe(queue);
  });

  it("drops an answer older than what is already known", () => {
    let queue = receive(EMPTY_QUEUE, snapshot("embedding"), 0);
    queue = receive(queue, snapshot("parsing"), 10);
    expect(queue.pending).toEqual([]);
    expect(queue.shown?.snapshot.status).toBe("embedding");
  });

  it("takes nothing after the end", () => {
    let queue = receive(EMPTY_QUEUE, snapshot("indexed"), 0);
    const after = receive(queue, snapshot("embedding"), 10);
    expect(after).toBe(queue);
    queue = receive(EMPTY_QUEUE, snapshot("failed", { error: "The file is locked." }), 0);
    expect(receive(queue, snapshot("indexed"), 10)).toBe(queue);
  });

  it("names the stage a failure stopped at", () => {
    let queue = receive(EMPTY_QUEUE, snapshot("parsing"), 0);
    queue = receive(queue, snapshot("chunking"), 10);
    queue = receive(queue, snapshot("embedding"), 20);
    queue = receive(queue, snapshot("failed", { error: "The embeddings could not be made." }), 30);
    const failure = queue.pending.at(-1);
    expect(failure?.snapshot.status).toBe("failed");
    expect(failure?.failedAt).toBe("embed");
  });

  it("plays Parse before a failure that came straight from the queue", () => {
    let queue = receive(EMPTY_QUEUE, snapshot("queued"), 0);
    queue = receive(queue, snapshot("failed", { error: "The PDF is a scan with no text in it." }), 10);
    expect(queue.pending.map((step) => step.snapshot.status)).toEqual(["parsing", "failed"]);
    expect(queue.pending.at(-1)?.failedAt).toBe("parse");
    expect(queue.pending[0]?.snapshot.error).toBeNull();
  });

  it("advances only one step per dwell, however late the timer fires", () => {
    let queue = receive(EMPTY_QUEUE, snapshot("queued"), 0);
    queue = receive(queue, snapshot("indexed"), 1);
    const later = advance(queue, 10_000);
    expect(later.shown?.snapshot.status).toBe("parsing");
    expect(later.pending).toHaveLength(3);
    expect(nextChangeAt(later)).toBe(10_000 + MIN_DWELL_MS);
  });
});
