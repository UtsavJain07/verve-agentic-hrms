import { describe, expect, it } from "vitest";

import { formatDuration, fullyEmbedded, isFinished, runningStage, stageAnnouncement, stageViews, type StageView } from "@/lib/knowledge/pipeline";
import type { IngestStatus } from "@/lib/knowledge/types";

import { snapshot } from "../../support/knowledge";

function states(views: StageView[]): string[] {
  return views.map((view) => view.state);
}

describe("the pipeline's stages", () => {
  it("waits on every stage while the file is queued", () => {
    expect(states(stageViews(snapshot("queued")))).toEqual(["waiting", "waiting", "waiting", "waiting"]);
  });

  it("runs one stage at a time, the ones before it done", () => {
    expect(states(stageViews(snapshot("parsing")))).toEqual(["running", "waiting", "waiting", "waiting"]);
    expect(states(stageViews(snapshot("chunking")))).toEqual(["done", "running", "waiting", "waiting"]);
    expect(states(stageViews(snapshot("embedding")))).toEqual(["done", "done", "running", "waiting"]);
    expect(states(stageViews(snapshot("indexed")))).toEqual(["done", "done", "done", "done"]);
  });

  it("counts pages and blocks, passages and their average size, and vectors made", () => {
    const [parse, chunk, embed, index] = stageViews(snapshot("indexed"));
    expect(parse?.detail).toBe("3 pages · 41 blocks");
    expect(chunk?.detail).toBe("14 passages · 362 tokens on average");
    expect(embed?.detail).toBe("14 of 14 embedded");
    expect(index?.detail).toBe("Ready");
  });

  it("leaves pages out for a file that has none", () => {
    const [parse] = stageViews(snapshot("chunking", { pages: null }));
    expect(parse?.detail).toBe("41 blocks");
  });

  it("says what a running stage is doing before it has counts", () => {
    expect(stageViews(snapshot("parsing"))[0]?.detail).toBe("Reading the file…");
    expect(stageViews(snapshot("chunking"))[1]?.detail).toBe("Cutting it into passages…");
    expect(stageViews(snapshot("embedding"))[2]?.detail).toBe("5 of 14 embedded");
  });

  it("times each finished stage", () => {
    const views = stageViews(snapshot("indexed"));
    expect(views.map((view) => view.time)).toEqual(["0.4 s", "0.1 s", "2.4 s", null]);
    expect(stageViews(snapshot("chunking"))[1]?.time).toBeNull();
  });

  it("marks the vectors still missing when a version is ready for keyword search only", () => {
    const partial = snapshot("indexed", { embeddedCount: 9 });
    expect(fullyEmbedded(partial)).toBe(false);
    const [, , embed, index] = stageViews(partial);
    expect(embed?.state).toBe("partial");
    expect(embed?.detail).toBe("9 of 14 embedded");
    expect(index?.detail).toBe("Ready for keyword search");
  });

  it("shows a failure, with its reason, on the stage it stopped at", () => {
    const failed = snapshot("failed", { error: "The PDF is a scan with no text in it." });
    const views = stageViews(failed, "parse");
    expect(states(views)).toEqual(["failed", "waiting", "waiting", "waiting"]);
    expect(views[0]?.detail).toBe("The PDF is a scan with no text in it.");
    expect(states(stageViews(failed, "embed"))).toEqual(["done", "done", "failed", "waiting"]);
  });

  it("works out the failed stage from the counts when no step before it is known", () => {
    const afterChunking = snapshot("failed", {
      counts: { blocks: 12, chunks: 4, embedded: null, tokens: 900, parseMs: 50, chunkMs: 20, embedMs: null },
      error: "The embeddings could not be made.",
    });
    expect(states(stageViews(afterChunking))).toEqual(["done", "done", "failed", "waiting"]);
    const unread = snapshot("failed", { error: "The file is locked.", counts: snapshot("queued").counts });
    expect(states(stageViews(unread))).toEqual(["failed", "waiting", "waiting", "waiting"]);
  });

  it("knows which statuses are finished and which stage each runs", () => {
    const statuses: IngestStatus[] = ["queued", "parsing", "chunking", "embedding", "indexed", "failed"];
    expect(statuses.filter(isFinished)).toEqual(["indexed", "failed"]);
    expect(statuses.map(runningStage)).toEqual([null, "parse", "chunk", "embed", null, null]);
  });
});

describe("durations", () => {
  it("rounds to a tenth of a second, and whole seconds past ten", () => {
    expect(formatDuration(null)).toBeNull();
    expect(formatDuration(40)).toBe("< 0.1 s");
    expect(formatDuration(380)).toBe("0.4 s");
    expect(formatDuration(9_949)).toBe("9.9 s");
    expect(formatDuration(12_400)).toBe("12 s");
  });
});

describe("announcements", () => {
  it("names each stage in one sentence that the counts within it never change", () => {
    expect(stageAnnouncement(snapshot("parsing"))).toBe("Parse: reading the file.");
    expect(stageAnnouncement(snapshot("embedding", { embeddedCount: 2 }))).toBe(stageAnnouncement(snapshot("embedding", { embeddedCount: 11 })));
    expect(stageAnnouncement(snapshot("indexed"))).toBe("Index: ready, 14 passages.");
    expect(stageAnnouncement(snapshot("indexed", { embeddedCount: 3 }))).toMatch(/^Index: ready for keyword search, 14 passages\./);
    expect(stageAnnouncement(snapshot("failed", { error: "The file is locked with a password." }))).toBe("Failed: The file is locked with a password.");
  });
});
