import { describe, expect, it } from "vitest";

import {
  barShare,
  emptyStageText,
  finalRows,
  formatScore,
  hitPlace,
  passageTags,
  searchOptions,
  stageHits,
  tagOf,
  thresholdSourceOf,
  timingRows,
  verdictOf,
} from "@/lib/knowledge/search";

import { searchExplain, stageHit } from "../../support/ask";

describe("the columns", () => {
  it("list each stage best first", () => {
    const explain = searchExplain({ keyword: [stageHit("c3", 2, 0.1), stageHit("c1", 1, 0.3)] });
    expect(stageHits(explain, "keyword").map((hit) => hit.chunk_id)).toEqual(["c1", "c3"]);
  });

  it("tag each passage with a letter that follows it across the columns, the final ones first", () => {
    expect([0, 1, 25, 26, 27, 51, 52].map(tagOf)).toEqual(["A", "B", "Z", "AA", "AB", "AZ", "BA"]);
    const tags = passageTags(searchExplain());
    // The final five, then the vector column's new c9, the keyword column's c3 and the reranked column's c7.
    expect(["c1", "c2", "c4", "c5", "c6", "c9", "c3", "c7"].map((chunk) => tags.get(chunk))).toEqual(["A", "B", "C", "D", "E", "F", "G", "H"]);
  });

  it("scale each score's bar to its own column", () => {
    expect(barShare(0.0325, [0.0325, 0.0161])).toBe(1);
    expect(barShare(0.0161, [0.0325, 0.0161])).toBeCloseTo(0.495, 3);
    expect(barShare(-2, [-2, 2])).toBe(0);
    expect(barShare(0, [0, 0])).toBe(1);
    expect(barShare(1, [])).toBe(0);
  });

  it("write scores to three figures", () => {
    expect([0.0161290322, 0.8123, 12.3456, null].map(formatScore)).toEqual(["0.0161", "0.812", "12.3", "–"]);
  });

  it("say where a passage is", () => {
    expect(hitPlace(stageHit("c1", 1, 1))).toBe("Leave policy v2 · Sick leave");
    expect(hitPlace(stageHit("c1", 1, 1, { section_path: [] }))).toBe("Leave policy v2");
  });

  it("say why a stage found nothing", () => {
    const keywordOnly = searchExplain({ mode: "keyword_only", degraded: ["embeddings_unavailable", "reranker_unavailable"], vector: [], reranked: [] });
    expect(emptyStageText(keywordOnly, "vector")).toBe("Skipped: the embeddings are unavailable.");
    expect(emptyStageText(keywordOnly, "reranked")).toBe("Skipped: the reranker is unavailable or switched off.");
    expect(emptyStageText(searchExplain(), "keyword")).toBe("No passage found.");
  });
});

describe("the final five", () => {
  it("are numbered as an answer's sources, with a passage passed over for the section cap where it fell", () => {
    const rows = finalRows(searchExplain());
    expect(rows.map((row) => [row.hit.chunk_id, row.place, row.capped])).toEqual([
      ["c1", 1, false],
      ["c2", 2, false],
      ["c3", null, true],
      ["c4", 3, false],
      ["c5", 4, false],
      ["c6", 5, false],
    ]);
  });

  it("come from the fused list when nothing was reranked", () => {
    const fused = [stageHit("c1", 1, 0.03), stageHit("c2", 2, 0.02)];
    const rows = finalRows(searchExplain({ reranked: [], fused, selected: fused }));
    expect(rows.map((row) => row.place)).toEqual([1, 2]);
  });

  it("are none when nothing would be cited", () => {
    expect(finalRows(searchExplain({ selected: [] }))).toEqual([]);
  });
});

describe("the abstention check in words", () => {
  it("says whether the question would get an answer, and why not", () => {
    expect(verdictOf({ abstain: false, reason: null, top_score: 0.9, threshold: 0.05, source: "provisional" })).toBe("Would answer");
    expect(verdictOf({ abstain: true, reason: "low_score", top_score: 0.01, threshold: 0.05, source: "calibrated" })).toBe(
      "Would abstain: the best score is under τ",
    );
    expect(verdictOf({ abstain: true, reason: "no_results", top_score: null, threshold: 0.05, source: null })).toBe("Would abstain: no passage was found");
  });

  it("says where τ comes from", () => {
    expect(["provisional", "fake", "calibrated", null].map((source) => thresholdSourceOf(source as never))).toEqual([
      "provisional, not tuned yet",
      "tuned on the demo models' recordings",
      "calibrated on the real models' recordings",
      "no threshold set",
    ]);
  });

  it("lists each stage's time as the API gives them", () => {
    expect(timingRows({ vector: 42, rerank_pairs: 230 })).toEqual([
      { label: "Vector", ms: 42 },
      { label: "Rerank pairs", ms: 230 },
    ]);
  });
});

describe("searchOptions", () => {
  it("runs nothing until there is a question of three characters", () => {
    expect(searchOptions("").enabled).toBe(false);
    expect(searchOptions("ab").enabled).toBe(false);
    expect(searchOptions("abc").enabled).toBe(true);
    expect(searchOptions("abc").queryKey).toEqual(["knowledge", "search", "abc"]);
  });
});
