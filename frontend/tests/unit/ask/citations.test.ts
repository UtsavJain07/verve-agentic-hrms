import { describe, expect, it } from "vitest";

import { chipLabel, citationFor, formatEffectiveDate, placeLine, sentenceParts, sourceHref, versionLine } from "@/lib/knowledge/citations";

import { citationEvent, LEAVE_CHUNK, LEAVE_DOCUMENT, LEAVE_VERSION, resetSeq, sentenceCitation } from "../../support/ask";

describe("sentenceParts", () => {
  it("splits a sentence into its words and its citation groups", () => {
    expect(sentenceParts("Sick leave lapses [1]. Earned leave carries [2, 3][4].")).toEqual([
      { kind: "text", text: "Sick leave lapses" },
      { kind: "cite", numbers: [1] },
      { kind: "text", text: ". Earned leave carries" },
      { kind: "cite", numbers: [2, 3, 4] },
      { kind: "text", text: "." },
    ]);
  });

  it("keeps a repeated number once in a group", () => {
    expect(sentenceParts("Twice [1][1].")).toEqual([
      { kind: "text", text: "Twice" },
      { kind: "cite", numbers: [1] },
      { kind: "text", text: "." },
    ]);
  });

  it("puts the citations at the end of a sentence that has none written in", () => {
    expect(sentenceParts("No markers here.", [sentenceCitation(2), sentenceCitation(1)])).toEqual([
      { kind: "text", text: "No markers here." },
      { kind: "cite", numbers: [2, 1] },
    ]);
  });

  it("leaves brackets that are not citations alone", () => {
    expect(sentenceParts("See [the table] below.")).toEqual([{ kind: "text", text: "See [the table] below." }]);
  });
});

describe("a source in words", () => {
  resetSeq();
  const source = citationEvent(1);

  it("gives the version and the date it took effect", () => {
    expect(formatEffectiveDate("2026-04-01")).toBe("1 April 2026");
    expect(formatEffectiveDate("not a date")).toBe("not a date");
    expect(versionLine(source)).toBe("v2 · in force from 1 April 2026");
  });

  it("gives the section and page, or nothing when neither is known", () => {
    expect(placeLine(source)).toBe("Sick leave › Carry forward");
    expect(placeLine({ ...source, page: 3 })).toBe("Sick leave › Carry forward · page 3");
    expect(placeLine({ ...source, section_path: [], page: null })).toBeNull();
  });

  it("names the chip for screen readers", () => {
    expect(chipLabel(1, source)).toBe("Source 1: Leave policy, version 2");
    expect(chipLabel(4, undefined)).toBe("Source 4");
  });

  it("links to the passage, with the supporting sentence marked when it is known", () => {
    expect(sourceHref(source, { start: 120, end: 168 })).toBe(`/app/knowledge/${LEAVE_DOCUMENT}?version=${LEAVE_VERSION}&chunk=${LEAVE_CHUNK}&hl=120-168`);
    expect(sourceHref(source)).toBe(`/app/knowledge/${LEAVE_DOCUMENT}?version=${LEAVE_VERSION}&chunk=${LEAVE_CHUNK}`);
  });

  it("finds a sentence's citation of a source", () => {
    expect(citationFor([sentenceCitation(1), sentenceCitation(2)], 2)?.n).toBe(2);
    expect(citationFor([sentenceCitation(1)], 3)).toBeUndefined();
  });
});
