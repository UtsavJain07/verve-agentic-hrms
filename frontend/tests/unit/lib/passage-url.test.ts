import { describe, expect, it } from "vitest";

import { parsePassageParams, passageHref } from "@/lib/knowledge/passage-url";

const DOCUMENT = "0193a7c2-0000-7000-8000-00000000d0c1";
const VERSION = "0193a7c2-0000-7000-8000-00000000fe12";
const CHUNK = "0193a7c2-0000-7000-8000-00000000c0a7";

/** What the policy page would read from `query`. */
function parsed(query: string) {
  return parsePassageParams(new URLSearchParams(query));
}

describe("passageHref", () => {
  it("opens the policy at the cited version and passage, with the span to mark", () => {
    expect(passageHref({ documentId: DOCUMENT, versionId: VERSION, chunkId: CHUNK, highlight: { start: 120, end: 184 } })).toBe(
      `/app/knowledge/${DOCUMENT}?version=${VERSION}&chunk=${CHUNK}&hl=120-184`,
    );
  });

  it("leaves the span out when none is known", () => {
    expect(passageHref({ documentId: DOCUMENT, versionId: VERSION, chunkId: CHUNK, highlight: null })).toBe(
      `/app/knowledge/${DOCUMENT}?version=${VERSION}&chunk=${CHUNK}`,
    );
  });

  it("keeps whatever it is given inside its own part of the address", () => {
    const href = passageHref({ documentId: "a/b?c", versionId: "v&chunk=x", chunkId: "#top", highlight: null });
    expect(href).toBe("/app/knowledge/a%2Fb%3Fc?version=v%26chunk%3Dx&chunk=%23top");
  });

  it("reads back what it builds", () => {
    const href = passageHref({ documentId: DOCUMENT, versionId: VERSION, chunkId: CHUNK, highlight: { start: 0, end: 1 } });
    expect(parsePassageParams(new URL(href, "https://verve.example.com").searchParams)).toEqual({
      versionId: VERSION,
      chunkId: CHUNK,
      highlight: { start: 0, end: 1 },
    });
  });
});

describe("parsePassageParams", () => {
  it("reads the version, the passage and the span", () => {
    expect(parsed(`version=${VERSION}&chunk=${CHUNK}&hl=120-184`)).toEqual({
      versionId: VERSION,
      chunkId: CHUNK,
      highlight: { start: 120, end: 184 },
    });
  });

  it("answers nulls for an address that asks for nothing", () => {
    expect(parsed("")).toEqual({ versionId: null, chunkId: null, highlight: null });
  });

  it("reads each part on its own, so one bad value leaves the others", () => {
    expect(parsed(`version=${VERSION}&chunk=passage-3&hl=5-1`)).toEqual({ versionId: VERSION, chunkId: null, highlight: null });
    expect(parsed(`chunk=${CHUNK}&hl=7-9`)).toEqual({ versionId: null, chunkId: CHUNK, highlight: { start: 7, end: 9 } });
  });

  it("accepts ids in capitals, as UUIDs may be written", () => {
    expect(parsed(`version=${VERSION.toUpperCase()}`).versionId).toBe(VERSION.toUpperCase());
  });

  it.each(["v2", "", `${VERSION}x`, ` ${VERSION}`, "0193a7c2000070008000000000000fe12", "../../admin"])("ignores the id %j", (value) => {
    expect(parsed(`version=${encodeURIComponent(value)}&chunk=${encodeURIComponent(value)}`)).toEqual({
      versionId: null,
      chunkId: null,
      highlight: null,
    });
  });

  it.each([
    ["a start after its end", "184-120"],
    ["an empty span", "40-40"],
    ["a negative start", "-3-40"],
    ["a negative end", "3--40"],
    ["fractions", "1.5-40"],
    ["exponents", "1e2-2e2"],
    ["words", "start-end"],
    ["one number", "40"],
    ["three numbers", "1-2-3"],
    ["spaces", " 1-40"],
    ["nothing", ""],
    ["a number too large to count exactly", "1-99999999999999999999"],
  ])("ignores a span with %s (%j)", (_, value) => {
    expect(parsed(`version=${VERSION}&hl=${encodeURIComponent(value)}`)).toEqual({ versionId: VERSION, chunkId: null, highlight: null });
  });

  it("reads the first value when a part is given twice", () => {
    expect(parsed(`hl=1-2&hl=3-4`).highlight).toEqual({ start: 1, end: 2 });
  });
});
