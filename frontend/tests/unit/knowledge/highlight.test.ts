import { describe, expect, it } from "vitest";

import { citedExcerpt, citedRange } from "@/lib/knowledge/highlight";
import { toChunkViews, toContentView } from "@/lib/knowledge/mappers";
import { codePointIndexer } from "@/lib/knowledge/offsets";
import { parsePassageParams, passageHref } from "@/lib/knowledge/passage-url";

import { chunkId, contentSource, DESK_POLICY, deskChunks, DOCUMENT_ID, VERSION_ID } from "../../support/knowledge";

const content = toContentView(contentSource(DESK_POLICY));
const { text } = content;
const chunks = toChunkViews(deskChunks(text), text);

function paramsFor(search: string) {
  return parsePassageParams(new URLSearchParams(search));
}

describe("the cited span", () => {
  it("is the sentence an answer's link names", () => {
    const sentence = "Book a desk up to 14 days ahead.";
    const start = text.indexOf(sentence);
    const href = passageHref({ documentId: DOCUMENT_ID, versionId: VERSION_ID, chunkId: chunkId(1), highlight: { start, end: start + sentence.length } });
    const range = citedRange(paramsFor(href.split("?")[1] ?? ""), text, chunks);
    expect(range && text.slice(range.start, range.end)).toBe(sentence);
  });

  it("is the whole passage when the link names no sentence", () => {
    const range = citedRange(paramsFor(`chunk=${chunkId(2)}`), text, chunks);
    expect(range).toEqual({ start: chunks[2]?.start, end: chunks[2]?.end });
  });

  it("is nothing for a passage that is not this version's, or a span past the end", () => {
    expect(citedRange(paramsFor(`chunk=${chunkId(9)}`), text, chunks)).toBeNull();
    expect(citedRange(paramsFor(`chunk=${chunkId(2)}`), text, null)).toBeNull();
    expect(citedRange(paramsFor(`hl=10-${text.length + 1}`), text, chunks)).toBeNull();
    expect(citedRange(paramsFor("hl=12-4"), text, chunks)).toBeNull();
    expect(citedRange(paramsFor("chunk=not-an-id"), text, chunks)).toBeNull();
  });

  it("counts the API's characters, one per code point, as string indices", () => {
    const emoji = "Bring a mug ☕ or a bottle 🥤 to the desk. Clean up before leaving.";
    // The API counts 🥤 as one character; JavaScript counts it as two.
    const start = [...emoji].indexOf("C");
    const range = citedRange(paramsFor(`hl=${start}-${[...emoji].length}`), emoji, null);
    expect(range && emoji.slice(range.start, range.end)).toBe("Clean up before leaving.");
  });
});

describe("offsets", () => {
  it("are their own indices in a text with no surrogate pairs", () => {
    const indexOf = codePointIndexer(text);
    expect([0, 5, text.length, text.length + 3, -1].map(indexOf)).toEqual([0, 5, text.length, text.length + 3, -1]);
  });

  it("move past each two-unit character, and stay past the end by as much", () => {
    const sample = "a🥤b🥤c";
    const indexOf = codePointIndexer(sample);
    expect([0, 1, 2, 3, 4, 5].map(indexOf)).toEqual([0, 1, 3, 4, 6, 7]);
    expect(indexOf(6)).toBe(sample.length + 1);
  });
});

describe("the announced excerpt", () => {
  it("is the cited words, cut at a word near the limit", () => {
    const long = `${"Every desk can be booked for a full day or half a day. ".repeat(5)}`;
    const excerpt = citedExcerpt(long, { start: 0, end: long.length }, 60);
    expect(excerpt.endsWith("…")).toBe(true);
    expect(excerpt.length).toBeLessThanOrEqual(61);
    expect(citedExcerpt("  Short\n and  sweet. ", { start: 0, end: 21 })).toBe("Short and sweet.");
  });
});
