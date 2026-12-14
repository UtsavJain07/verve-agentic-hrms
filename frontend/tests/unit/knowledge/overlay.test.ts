import { describe, expect, it } from "vitest";

import { documentModel, tableSpans, visibleRuns } from "@/lib/knowledge/blocks";
import { toChunkViews, toContentView } from "@/lib/knowledge/mappers";
import { chunkHue, firstVisible, leadRanges, overlayLayout, piecesIn, type Segment } from "@/lib/knowledge/overlay";

import { contentSource, DESK_POLICY, deskChunks } from "../../support/knowledge";

const content = toContentView(contentSource(DESK_POLICY));
const { text } = content;
const model = documentModel(content);
const runs = visibleRuns(model);
const chunks = toChunkViews(deskChunks(text), text);

function words(segment: Segment): string {
  return text.slice(segment.start, segment.end);
}

describe("the first visible character", () => {
  it("is where a range starts, or where the next shown stretch starts inside it", () => {
    const runsShown = [
      { start: 2, end: 10 },
      { start: 14, end: 20 },
    ];
    expect(firstVisible(runsShown, { start: 4, end: 30 })).toBe(4);
    expect(firstVisible(runsShown, { start: 0, end: 30 })).toBe(2);
    expect(firstVisible(runsShown, { start: 10, end: 30 })).toBe(14);
    expect(firstVisible(runsShown, { start: 10, end: 14 })).toBeNull();
    expect(firstVisible(runsShown, { start: 25, end: 30 })).toBeNull();
  });
});

describe("the passage overlay", () => {
  const layout = overlayLayout(text.length, runs, chunks, null, leadRanges(chunks, tableSpans(model)));

  it("cuts the whole text into segments that meet end to end", () => {
    expect(layout.segments[0]?.start).toBe(0);
    expect(layout.segments.at(-1)?.end).toBe(text.length);
    for (let index = 1; index < layout.segments.length; index += 1) {
      expect(layout.segments[index]?.start).toBe(layout.segments[index - 1]?.end);
    }
  });

  it("knows which passages cover each segment, two where one repeats the sentence before it", () => {
    const overlap = layout.segments.filter((segment) => segment.chunks.length === 2);
    expect(overlap.map(words)).toEqual(["It applies to everyone who works from an office."]);
    expect(overlap[0]?.chunks).toEqual([0, 1]);
    const opening = layout.segments.find((segment) => words(segment).includes("This policy explains"));
    expect(opening?.chunks).toEqual([0]);
  });

  it("puts each passage's ordinal tile on the first character the page shows of it", () => {
    // The first passage starts with "# ", which the page leaves out.
    expect(layout.tileAt[0]).toBe(text.indexOf("Desk booking policy"));
    expect(layout.tileAt[1]).toBe(text.indexOf("It applies to everyone"));
    expect(layout.tileAt[2]).toBe(text.indexOf("Desk zones"));
    // The last passage starts at a table row's pipe: its tile goes on the row's first cell.
    expect(layout.tileAt[3]).toBe(text.indexOf("Visitors"));
    for (const at of layout.tileAt) {
      expect(layout.segments.some((segment) => segment.start === at)).toBe(true);
    }
  });

  it("draws the table's header row again for the part of the table that repeats it", () => {
    const leads = leadRanges(chunks, tableSpans(model));
    expect(leads.slice(0, 3)).toEqual([null, null, null]);
    expect(leads[3] && text.slice(leads[3].start, leads[3].end)).toBe("| Zone | Floor | Desks |");
    const header = layout.segments.filter((segment) => segment.repeats.length > 0);
    expect(header.map(words).join("")).toBe("| Zone | Floor | Desks |");
    expect(header.every((segment) => segment.repeats.join() === "3" && segment.chunks.join() === "2")).toBe(true);
  });

  it("ignores a repeat that does not start inside a table", () => {
    const stray = chunks.map((chunk, index) => (index === 1 ? { ...chunk, leadChars: 12 } : chunk));
    expect(leadRanges(stray, tableSpans(model))[1]).toBeNull();
  });

  it("marks nothing while the passages are hidden", () => {
    const plain = overlayLayout(text.length, runs, null, null);
    expect(plain.segments).toEqual([{ start: 0, end: text.length, chunks: [], repeats: [], highlighted: false }]);
    expect(plain.tileAt).toEqual([]);
    expect(plain.highlightAt).toBeNull();
  });

  it("clips a passage that runs past the text, and drops one wholly outside it", () => {
    const outside = [...chunks.slice(0, 1), { ...chunks[1]!, start: text.length + 5, end: text.length + 40 }, { ...chunks[2]!, end: text.length + 99 }];
    const clipped = overlayLayout(text.length, runs, outside, null);
    expect(clipped.tileAt[1]).toBeNull();
    expect(clipped.segments.at(-1)?.end).toBe(text.length);
    expect(clipped.segments.at(-1)?.chunks).toEqual([2]);
  });
});

describe("the citation highlight", () => {
  const sentence = "Cancel a booking you no longer need by 10:00 on the day.";
  const start = text.indexOf(sentence);
  const cited = { start, end: start + sentence.length };

  it("marks exactly the cited characters, with or without the passages", () => {
    for (const shown of [chunks, null]) {
      const layout = overlayLayout(text.length, runs, shown, cited);
      expect(layout.segments.filter((segment) => segment.highlighted).map(words).join("")).toBe(sentence);
      expect(layout.highlightAt).toBe(start);
    }
  });

  it("finds the first character the page shows when the cited span starts on a joint", () => {
    const fromBullet = { start: start - 2, end: cited.end };
    expect(overlayLayout(text.length, runs, null, fromBullet).highlightAt).toBe(start);
  });

  it("ignores a span that does not fit the text", () => {
    expect(overlayLayout(text.length, runs, chunks, { start: 10, end: text.length + 1 }).highlightAt).toBeNull();
    expect(overlayLayout(text.length, runs, chunks, { start: 10, end: 10 }).segments.some((segment) => segment.highlighted)).toBe(false);
  });
});

describe("pieces of a run", () => {
  it("are the segments inside it, cut to its edges", () => {
    const layout = overlayLayout(text.length, runs, chunks, null);
    const paragraph = runs[1]!;
    const pieces = piecesIn(layout.segments, paragraph);
    expect(pieces.map((piece) => text.slice(piece.start, piece.end)).join("")).toBe(text.slice(paragraph.start, paragraph.end));
    expect(pieces.map((piece) => piece.chunks.length)).toEqual([1, 2]);
  });
});

describe("passage hues", () => {
  it("cycle through the eight department hues", () => {
    expect([0, 1, 7, 8, 9].map(chunkHue)).toEqual([0, 1, 7, 0, 1]);
    expect(chunkHue(-1)).toBe(7);
  });
});
