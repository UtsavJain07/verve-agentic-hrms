import { describe, expect, it } from "vitest";

import { blindChangedText, isCandidateLabel, shownBlind } from "@/lib/recruiting/blind";
import {
  batchPercent,
  batchStatusText,
  codePointIndexer,
  failedApplicationIds,
  isBatchOpen,
  isTestModel,
  matchText,
  orderedFlags,
  parseTotal,
  quarantinedSpansOf,
  quoteAnchorId,
  quoteSpansOf,
  rankScreenings,
  rejectionOf,
  resumeNodes,
  scorecardText,
  screenButtonLabel,
  tileFills,
  totalLabel,
  totalText,
  yearsText,
  type QuoteSpan,
  type ResumeNode,
} from "@/lib/recruiting/screening";

import { INJECTED_LINE, POSTGRES_QUOTE, PYTHON_QUOTE, RESUME_TEXT, batch, screening, spanOf, summary } from "./fixtures";

describe("totals and tiles", () => {
  it("reads the API's decimal total, kept within 0 to 3", () => {
    expect(parseTotal("2.40")).toBe(2.4);
    expect(parseTotal("3.50")).toBe(3);
    expect(parseTotal("-1")).toBe(0);
    expect(parseTotal(null)).toBeNull();
    expect(parseTotal(" ")).toBeNull();
    expect(parseTotal("high")).toBeNull();
  });

  it("writes a total with two decimals, out of 3", () => {
    expect(totalText(2.4)).toBe("2.40");
    expect(totalLabel(1)).toBe("1.00 out of 3");
  });

  it("fills a tile per whole point and part of the next", () => {
    const fills = tileFills(2.4);
    expect(fills.slice(0, 2)).toEqual([1, 1]);
    expect(fills[2]).toBeCloseTo(0.4);
    expect(tileFills(0)).toEqual([0, 0, 0]);
    expect(tileFills(3)).toEqual([1, 1, 1]);
    expect(tileFills(7)).toEqual([1, 1, 1]);
  });
});

describe("flags and sources", () => {
  it("puts the warning about instructions first and drops repeats", () => {
    expect(orderedFlags(["must_have_unmet", "guard_truncated", "injection_suspected", "must_have_unmet"])).toEqual(["injection_suspected", "must_have_unmet", "guard_truncated"]);
  });

  it("tells the test model's screenings apart", () => {
    expect(isTestModel("fake")).toBe(true);
    expect(isTestModel("live")).toBe(false);
    expect(isTestModel(null)).toBe(false);
    expect(isTestModel(undefined)).toBe(false);
  });
});

describe("ranking and batches", () => {
  it("ranks finished screenings in the API's order and leaves failed ones unranked", () => {
    const ranked = rankScreenings([summary("s1", "Tara Menon", "2.40"), summary("s2", "Ira Shah", "1.10"), summary("s3", "Dev Rao", null)]);
    expect(ranked.map((row) => row.rank)).toEqual([1, 2, null]);
    expect(ranked.map((row) => row.total)).toEqual([2.4, 1.1, null]);
  });

  it("names the applicants still to screen and the failed ones to try again", () => {
    expect(screenButtonLabel(20)).toBe("Screen 20 applicants");
    expect(screenButtonLabel(1)).toBe("Screen 1 applicant");
    expect(failedApplicationIds([summary("s1", "Tara Menon", "2.00"), summary("s2", "Ira Shah", null)])).toEqual(["app-s2"]);
  });

  it("follows a batch while it is queued or running", () => {
    expect(isBatchOpen(batch())).toBe(true);
    expect(isBatchOpen(batch({ status: "running" }))).toBe(true);
    expect(isBatchOpen(batch({ status: "partial" }))).toBe(false);
    expect(isBatchOpen(null)).toBe(false);
    expect(batchPercent(batch({ status: "running", done: 9, failed: 1 }))).toBe(50);
    expect(batchPercent(batch({ total: 0 }))).toBe(0);
  });

  it("says where a batch stands", () => {
    expect(batchStatusText(batch())).toBe("Waiting to start…");
    expect(batchStatusText(batch({ status: "running", done: 11 }))).toBe("Screening 12 of 20…");
    expect(batchStatusText(batch({ status: "running", done: 20 }))).toBe("Screening 20 of 20…");
    expect(batchStatusText(batch({ status: "done", done: 20 }))).toBe("Screened 20 applicants");
    expect(batchStatusText(batch({ status: "done", done: 1, total: 1 }))).toBe("Screened 1 applicant");
    expect(batchStatusText(batch({ status: "partial", done: 18, failed: 2 }))).toBe("Screened 18 of 20; 2 could not be screened");
    expect(batchStatusText(batch({ status: "failed" }))).toBe("The screening could not run");
  });
});

describe("evidence", () => {
  it("anchors each quote by criterion and ordinal", () => {
    expect(quoteAnchorId("c2", 1)).toBe("q-c2-1");
  });

  it("gives a reason for every quote that does not count", () => {
    expect(rejectionOf({ verified: true, rejected_because: null })).toBeNull();
    expect(rejectionOf({ verified: false, rejected_because: "quarantined" })).toBe("inside text flagged as instructions");
    expect(rejectionOf({ verified: false, rejected_because: "too_short" })).toBe("too short to check");
    expect(rejectionOf({ verified: false, rejected_because: null })).toBe("not in the resume");
  });

  it("says how closely a quote was found", () => {
    expect(matchText({ match: "exact", similarity: null })).toBe("Found word for word");
    expect(matchText({ match: "fuzzy", similarity: 0.94 })).toBe("Found nearly word for word (94% alike)");
    expect(matchText({ match: "fuzzy", similarity: null })).toBe("Found nearly word for word");
    expect(matchText({ match: "none", similarity: null })).toBe("Not found");
  });

  it("writes total experience in years", () => {
    expect(yearsText("5.8")).toBe("5.8 years");
    expect(yearsText("1")).toBe("1 year");
    expect(yearsText(null)).toBeNull();
    expect(yearsText("several")).toBeNull();
  });
});

/** The parts as a compact string: `[id|…]` a highlight, `[~id|…]` its continuation, `{…}` quarantined text, `{!…}` where a quarantined span starts. */
function render(nodes: readonly ResumeNode[]): string {
  return nodes
    .map((node) => {
      if (node.kind === "text") {
        return node.quarantined ? `{${node.quarantineStart ? "!" : ""}${node.text}}` : node.text;
      }
      return `[${node.anchorId === null ? "~" : ""}${node.quoteId}|${render(node.children)}]`;
    })
    .join("");
}

/** The plain text the parts hold, in order. */
function plain(nodes: readonly ResumeNode[]): string {
  return nodes.map((node) => (node.kind === "text" ? node.text : plain(node.children))).join("");
}

/** Every anchor id in the parts. */
function anchors(nodes: readonly ResumeNode[]): string[] {
  return nodes.flatMap((node) => (node.kind === "text" ? [] : [...(node.anchorId === null ? [] : [node.anchorId]), ...anchors(node.children)]));
}

/** Whether every node's key is unique among its siblings, all the way down. */
function keysUnique(nodes: readonly ResumeNode[]): boolean {
  const keys = nodes.map((node) => node.key);
  return new Set(keys).size === keys.length && nodes.every((node) => node.kind === "text" || keysUnique(node.children));
}

const TEXT = "abcdefghij";

function quote(id: string, start: number, end: number): QuoteSpan {
  return { id, start, end };
}

describe("the resume with its highlights", () => {
  it("leaves text without quotes or quarantine as one part", () => {
    expect(render(resumeNodes(TEXT, [], []))).toBe(TEXT);
    expect(resumeNodes("", [], [])).toEqual([]);
  });

  it("highlights separate and adjacent quotes side by side", () => {
    expect(render(resumeNodes(TEXT, [quote("B", 3, 6), quote("A", 0, 3)], []))).toBe("[A|abc][B|def]ghij");
    expect(render(resumeNodes(TEXT, [quote("A", 1, 2), quote("B", 5, 7)], []))).toBe("a[A|b]cde[B|fg]hij");
  });

  it("nests a quote inside another", () => {
    expect(render(resumeNodes(TEXT, [quote("A", 1, 8), quote("B", 3, 5)], []))).toBe("a[A|bc[B|de]fgh]ij");
  });

  it("splits a quote that starts inside another and runs past it, the first part keeping the anchor", () => {
    const nodes = resumeNodes(TEXT, [quote("A", 1, 5), quote("B", 3, 8)], []);
    expect(render(nodes)).toBe("a[A|bc[B|de]][~B|fgh]ij");
    expect(anchors(nodes)).toEqual(["A", "B"]);
    expect(keysUnique(nodes)).toBe(true);
  });

  it("keeps both anchors of two quotes over the same text", () => {
    const nodes = resumeNodes(TEXT, [quote("B", 2, 5), quote("A", 2, 5)], []);
    expect(render(nodes)).toBe("ab[A|[B|cde]]fghij");
    expect(anchors(nodes).sort()).toEqual(["A", "B"]);
  });

  it("clamps quotes at the text's edges and drops empty ones", () => {
    expect(render(resumeNodes(TEXT, [quote("A", -2, 2), quote("B", 8, 20), quote("C", 4, 4), quote("D", 12, 14)], []))).toBe("[A|ab]cdefgh[B|ij]");
    expect(render(resumeNodes(TEXT, [quote("A", 0, 10)], []))).toBe("[A|abcdefghij]");
  });

  it("marks quarantined text, labelling only where each span starts", () => {
    expect(render(resumeNodes(TEXT, [], [[4, 7]]))).toBe("abcd{!efg}hij");
    expect(render(resumeNodes(TEXT, [], [[1, 3], [3, 5], [8, 20], [6, 6]]))).toBe("a{!bcde}fgh{!ij}");
  });

  it("splits quarantined text at a highlight's edge", () => {
    const nodes = resumeNodes(TEXT, [quote("A", 2, 6)], [[4, 8]]);
    expect(render(nodes)).toBe("ab[A|cd{!ef}]{gh}ij");
    expect(keysUnique(nodes)).toBe(true);
  });

  it("always holds the whole text, in order, with unique keys", () => {
    const cases: [QuoteSpan[], [number, number][]][] = [
      [[quote("A", 0, 4), quote("B", 2, 9), quote("C", 3, 6), quote("D", 5, 10)], [[1, 7]]],
      [[quote("A", 1, 9), quote("B", 1, 9), quote("C", 9, 10)], [[0, 10]]],
      [[quote("A", 6, 3)], [[9, 2]]],
    ];
    for (const [quotes, zones] of cases) {
      const nodes = resumeNodes(TEXT, quotes, zones);
      expect(plain(nodes)).toBe(TEXT);
      expect(keysUnique(nodes)).toBe(true);
    }
  });
});

describe("offsets from the API", () => {
  it("leaves offsets alone in text without characters outside the basic plane", () => {
    const index = codePointIndexer("Python");
    expect(index(3)).toBe(3);
  });

  it("turns code point offsets into string indices past an emoji", () => {
    const text = "\u{1F642} Built Python services.";
    const index = codePointIndexer(text);
    expect(text.slice(index(8), index(14))).toBe("Python");
    expect(index(99)).toBe(text.length);
    expect(index(-1)).toBe(0);
  });

  it("finds the verified quotes and the quarantined spans of a screening", () => {
    const spans = quoteSpansOf(screening());
    expect(spans.map((span) => span.id)).toEqual(["q-c1-1", "q-c2-1", "q-c2-2"]);
    const [python, postgres] = spans;
    expect(RESUME_TEXT.slice(python?.start, python?.end)).toBe(PYTHON_QUOTE);
    expect(RESUME_TEXT.slice(postgres?.start, postgres?.end)).toBe(POSTGRES_QUOTE);
    expect(quarantinedSpansOf(screening())).toEqual([spanOf(INJECTED_LINE)]);
  });

  it("converts a screening's offsets when its text holds an emoji", () => {
    const text = `\u{1F642} ${RESUME_TEXT}`;
    const [start, end] = spanOf(PYTHON_QUOTE);
    const base = screening();
    const shifted = screening({
      screened_text: text,
      criteria: base.criteria.map((criterion) => ({
        ...criterion,
        evidence: criterion.evidence.map((item) => (item.span_start === null || item.span_end === null ? item : { ...item, span_start: item.span_start + 2, span_end: item.span_end + 2 })),
      })),
      guard: base.guard === null ? null : { ...base.guard, quarantined: base.guard.quarantined.map(([from, to]) => [(from ?? 0) + 2, (to ?? 0) + 2]) },
    });
    const python = quoteSpansOf(shifted)[0];
    expect(text.slice(python?.start, python?.end)).toBe(PYTHON_QUOTE);
    expect(python?.start).toBe(start + 3);
    expect(python?.end).toBe(end + 3);
    const [zone] = quarantinedSpansOf(shifted);
    expect(text.slice(zone?.[0], zone?.[1])).toBe(INJECTED_LINE);
  });
});

describe("copying a scorecard", () => {
  it("copies the total, the flags and each criterion's verified quotes", () => {
    const text = scorecardText(screening());
    expect(text.split("\n")[0]).toBe("Tara Menon: 1.40 out of 3 (rubric revision 1)");
    expect(text).toContain("Flags: Instructions aimed at AI, Must-have unmet");
    expect(text).toContain("Python (weight 30, must-have): 1 out of 3");
    expect(text).toContain(`  “${PYTHON_QUOTE}”`);
    expect(text).toContain("Communication (weight 40): 0 out of 3, no evidence");
    expect(text).not.toContain(INJECTED_LINE);
    expect(text).not.toContain("Led communication work");
  });
});

describe("blind mode", () => {
  it("tells a blind label from a name", () => {
    expect(isCandidateLabel("Candidate 07")).toBe(true);
    expect(isCandidateLabel("Tara Menon")).toBe(false);
    expect(isCandidateLabel("Candidate")).toBe(false);
  });

  it("shows a scorecard blind when the API leaves out its resume", () => {
    expect(shownBlind(screening())).toBe(false);
    expect(shownBlind(screening({ resume_id: null }))).toBe(true);
    expect(blindChangedText(true)).toBe("Blind mode turned on");
    expect(blindChangedText(false)).toBe("Blind mode turned off");
  });
});
