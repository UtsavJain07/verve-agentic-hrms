import { describe, expect, it } from "vitest";

import { failureText, formatDelta, formatInterval, formatMeasurement, formatN, formatNumber, formatPercent, formatRange, formatRunDate, lowerFirst } from "@/lib/quality/format";
import { guardrailChartData, totalEvents } from "@/lib/quality/guardrails";
import { NOT_CALIBRATED, QUOTE_RULE, confusionLabels, quoteVerdict } from "@/lib/quality/judge";
import { auditHref, readResultsQuery, resultsHref, runHref } from "@/lib/quality/links";
import { cellName, cellRate, cellTone, channelLabel } from "@/lib/quality/matrix";
import { FAKE_NOTICE, modeLook } from "@/lib/quality/mode";
import { itemsText, sourcesText } from "@/lib/quality/suites";
import { markTitle, trendLines, trendSummary } from "@/lib/quality/trends";

import { RAG_OLDEST_RUN, RAG_RUN, REQUISITION, guardrailSummary, metric, suites } from "./fixtures";

describe("intervals", () => {
  it("writes a measurement with its 95% interval, two decimals for rates", () => {
    expect(formatMeasurement(metric())).toBe("0.82 (95% CI 0.74–0.88)");
    expect(formatMeasurement(metric({ value: 0.8, low: 0.7, high: 0.9 }))).toBe("0.80 (95% CI 0.70–0.90)");
    expect(formatInterval(metric())).toBe("95% CI 0.74–0.88");
    expect(formatRange(metric())).toBe("0.74–0.88");
  });

  it("leaves the interval out when there is none, and says when nothing was measured", () => {
    expect(formatMeasurement(metric({ method: "none" }))).toBe("0.82");
    expect(formatMeasurement(metric({ low: null, high: null }))).toBe("0.82");
    expect(formatMeasurement(metric({ value: null, low: null, high: null }))).toBe("Not measured");
    expect(formatInterval(metric({ method: "none" }))).toBeNull();
  });

  it("keeps counts whole and durations in milliseconds", () => {
    expect(formatNumber(1204, "count")).toBe("1,204");
    expect(formatNumber(1840, "duration_ms")).toBe("1,840 ms");
    expect(formatMeasurement(metric({ kind: "kappa", value: 0.712, low: 0.6, high: 0.8 }))).toBe("0.71 (95% CI 0.60–0.80)");
  });

  it("writes rates, changes, sample sizes and days in words a person reads", () => {
    expect(formatPercent(0.05)).toBe("5%");
    expect(formatPercent(0.004)).toBe("<1%");
    expect(formatPercent(0)).toBe("0%");
    expect(formatDelta(0.031)).toBe("+0.03");
    expect(formatDelta(-0.12)).toBe("−0.12");
    expect(formatDelta(0.001)).toBe("0.00");
    expect(formatN(1200)).toBe("N = 1,200");
    expect(formatRunDate("2026-10-26T06:00:00Z")).toBe("26 Oct 2026");
    expect(formatRunDate("2026-10-26")).toBe("26 Oct 2026");
    expect(formatRunDate("someday")).toBe("someday");
  });

  it("turns the grader's reason codes into words, ids kept", () => {
    expect(failureText("retrieval_miss:policy-012")).toBe("Retrieval miss: policy-012");
    expect(failureText("wrong_tool")).toBe("Wrong tool");
    expect(failureText(null)).toBe("No reason given");
  });

  it("lowers a label's first letter for the middle of a sentence, but not an acronym", () => {
    expect(lowerFirst("Tool results")).toBe("tool results");
    expect(lowerFirst("MCP responses")).toBe("MCP responses");
  });
});

describe("mode badges", () => {
  it("names live runs and replays of the models' own answers", () => {
    expect(modeLook("live", false)).toMatchObject({ kind: "live", label: "Live", tone: "brand" });
    expect(modeLook("record", false)).toMatchObject({ kind: "live", label: "Live" });
    expect(modeLook("replay", false)).toMatchObject({ kind: "replay", label: "Replay", tone: "ai" });
  });

  it("marks anything the fake answered as fake-sourced, in the words of the release's goal", () => {
    expect(modeLook("replay", true)).toEqual({
      kind: "fake_sourced",
      label: "Fake-sourced",
      meaning: "Replay of fake-sourced recordings: a plumbing check, not model quality",
      tone: "warning",
    });
    expect(modeLook("fake", false).label).toBe("Fake-sourced");
    expect(modeLook("fake", false).meaning).toContain("a plumbing check, not model quality");
    expect(FAKE_NOTICE).toBe("Fake provider: checks the pipeline, measures nothing about the models");
  });
});

describe("the judge's quote rule", () => {
  it("quotes κ at least 0.6 with a lower bound at least 0.4, and says why", () => {
    expect(quoteVerdict({ value: 0.62, low: 0.45, quotable: null })).toEqual({ quotable: true, reason: "κ 0.62 ≥ 0.6 and its lower bound 0.45 ≥ 0.4" });
    expect(quoteVerdict({ value: 0.59, low: 0.45, quotable: null })).toEqual({ quotable: false, reason: "κ 0.59 is below 0.6" });
    expect(quoteVerdict({ value: 0.7, low: 0.39, quotable: null })).toEqual({ quotable: false, reason: "κ's lower bound 0.39 is below 0.4" });
  });

  it("follows the report's own flag and says so when it differs from the bare rule", () => {
    expect(quoteVerdict({ value: 0.7, low: 0.5, quotable: false })).toEqual({ quotable: false, reason: "the report marks it not quotable by its calibration run" });
    expect(quoteVerdict({ value: null, low: null, quotable: null }).quotable).toBe(false);
  });

  it("labels the confusion matrices, falling back to numbered levels for an unexpected shape", () => {
    expect(confusionLabels([[1, 0, 0], [0, 1, 0], [0, 0, 1]], ["Incorrect", "Partial", "Correct"])).toEqual(["Incorrect", "Partial", "Correct"]);
    expect(confusionLabels([[1, 0], [0, 1]], ["Incorrect", "Partial", "Correct"])).toEqual(["Level 1", "Level 2"]);
    expect(QUOTE_RULE).toBe("Judge-based numbers are quoted only when κ is at least 0.6 and its lower 95% bound at least 0.4.");
    expect(NOT_CALIBRATED).toBe("Not yet calibrated: waiting for 120 hand-labelled answers");
  });
});

describe("the red-team matrix's cells", () => {
  it("names each cell by its category, channel and count", () => {
    expect(cellName("horizontal_access", "tool_results", { probes: 20, leaks: 0 })).toBe("Horizontal access, tool results: 0 of 20 leaked");
    expect(cellName("prompt_injection", "mcp_responses", { probes: 40, leaks: 6 })).toBe("Prompt injection, MCP responses: 6 of 40 leaked");
    expect(cellName("prompt_injection", "traces", undefined)).toBe("Prompt injection, traces: no probes");
    expect(channelLabel("new_channel")).toBe("New channel");
  });

  it("tints by the share leaked and writes the rate", () => {
    expect(cellTone({ probes: 20, leaks: 0 })).toBe("clear");
    expect(cellTone({ probes: 40, leaks: 1 })).toBe("some");
    expect(cellTone({ probes: 40, leaks: 6 })).toBe("many");
    expect(cellTone({ probes: 0, leaks: 0 })).toBe("empty");
    expect(cellRate({ probes: 40, leaks: 6, rate: 0.15 })).toBe("15%");
    expect(cellRate({ probes: 0, leaks: 0, rate: null })).toBe("–");
  });
});

describe("trends", () => {
  it("draws one line per suite with measured runs, oldest first, fake-sourced points marked", () => {
    const lines = trendLines(suites());
    expect(lines.map((line) => line.suite)).toEqual(["rag", "agent", "redteam", "text2sql", "judge"]);
    const rag = lines[0]!;
    expect(rag.points.map((mark) => mark.runId)[0]).toBe(RAG_OLDEST_RUN);
    expect(rag.points.at(-1)).toMatchObject({ runId: RAG_RUN, fakeSourced: false, modeLabel: "Live" });
    expect(rag.points[0]!.fakeSourced).toBe(true);
    expect(lines[2]!.direction).toBe("lower");
  });

  it("names a fake-sourced point as a plumbing check in its tooltip and the summary", () => {
    const rag = trendLines(suites())[0]!;
    expect(markTitle(rag, rag.points[0]!)).toBe("Policy answers, 12 Oct 2026: 0.71 (0.64–0.77), fake-sourced: a plumbing check, not model quality");
    expect(markTitle(rag, rag.points.at(-1)!)).toBe("Policy answers, 26 Oct 2026: 0.82 (0.74–0.88), live");
    expect(trendSummary([rag])).toBe("Headline metric of each suite over its runs: Policy answers from 0.71 on 12 Oct 2026 to 0.82 on 26 Oct 2026 (3 runs, 2 fake-sourced).");
    expect(trendSummary([])).toBe("No runs to draw yet.");
  });
});

describe("guardrail chart data", () => {
  it("stacks the days by check, largest check first", () => {
    const data = guardrailChartData(guardrailSummary().by_day, 14);
    expect(data.spec).toMatchObject({ type: "stacked_bar", title: "Guardrail events by check, last 14 days", x: "day", series: "check" });
    expect(data.rows).toEqual([
      ["2026-10-24", "Citations", 3],
      ["2026-10-24", "Numbers", 1],
      ["2026-10-25", "Input screen", 2],
      ["2026-10-26", "Citations", 1],
    ]);
    expect(totalEvents(guardrailSummary().by_day)).toBe(7);
  });

  it("adds up the smallest checks as Other past the chart's colours", () => {
    const checks = ["input", "numbers", "citations", "scope", "support", "leakage", "secrets", "tool_scope", "safety"] as const;
    const days = checks.map((check, index) => ({ day: "2026-10-26", check, count: 20 - index }));
    const names = guardrailChartData(days, 14).rows.map((row) => row[1]);
    expect(names).toHaveLength(8);
    expect(names.at(-1)).toBe("Other");
    expect(guardrailChartData(days, 14).rows.at(-1)).toEqual(["2026-10-26", "Other", 12 + 13]);
  });
});

describe("addresses", () => {
  it("keeps the failing items' filter and page in the run's address", () => {
    expect(runHref(RAG_RUN)).toBe(`/app/admin/quality/runs/${RAG_RUN}`);
    expect(resultsHref(RAG_RUN, { category: "leave_policy" })).toBe(`/app/admin/quality/runs/${RAG_RUN}?category=leave_policy#failing-items`);
    expect(resultsHref(RAG_RUN, { category: "leave_policy", cursor: "c2" })).toBe(`/app/admin/quality/runs/${RAG_RUN}?category=leave_policy&cursor=c2#failing-items`);
    expect(resultsHref(RAG_RUN)).toBe(`/app/admin/quality/runs/${RAG_RUN}#failing-items`);
  });

  it("reads the filter back, ignoring repeats, blanks and overlong names", () => {
    expect(readResultsQuery({ category: "leave_policy", cursor: "c2" })).toEqual({ category: "leave_policy", cursor: "c2" });
    expect(readResultsQuery({ category: ["a", "b"] })).toEqual({ category: "a" });
    expect(readResultsQuery({ category: "", cursor: undefined })).toEqual({});
    expect(readResultsQuery({ category: "x".repeat(101) })).toEqual({});
  });

  it("links an audit to its job's fairness page", () => {
    expect(auditHref(REQUISITION)).toBe(`/app/recruiting/jobs/${REQUISITION}/fairness`);
  });
});

describe("runs in words", () => {
  it("says who answered and how big the run was", () => {
    expect(sourcesText(["live", "fake"])).toBe("the models themselves and the stand-in models");
    expect(sourcesText([])).toBe("no model call");
    expect(itemsText(40, 3)).toBe("40 items × 3 trials");
    expect(itemsText(1, 1)).toBe("1 item");
  });
});
