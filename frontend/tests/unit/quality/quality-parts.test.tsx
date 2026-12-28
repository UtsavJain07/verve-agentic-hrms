import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { FairnessPanel } from "@/components/quality/fairness-panel";
import { GuardrailPanel } from "@/components/quality/guardrail-panel";
import { JudgeAgreement } from "@/components/quality/judge-agreement";
import { JudgeCard } from "@/components/quality/judge-card";
import { ModeBadge } from "@/components/quality/mode-badge";
import { RedteamMatrix } from "@/components/quality/redteam-matrix";
import { SuiteCard } from "@/components/quality/suite-card";
import TrendsChart from "@/components/quality/trends-chart";
import { TrendsSection } from "@/components/quality/trends-section";
import { trendLines } from "@/lib/quality/trends";

import {
  PROMPT_SHA,
  RAG_RUN,
  REDTEAM_RUN,
  REQUISITION,
  emptyMatrix,
  emptySuite,
  fairnessView,
  guardrailEvent,
  guardrailSummary,
  judgeCard,
  metric,
  redteamMatrix,
  suiteCard,
  suites,
} from "./fixtures";

/* The two islands load their code after the page; here they stand in as markers. */
vi.mock("@/components/quality/guardrail-loader", () => ({ GuardrailLoader: () => <div data-testid="guardrail-loader" /> }));
vi.mock("@/components/quality/trends-loader", () => ({ TrendsLoader: () => <div data-testid="trends-loader" /> }));

describe("mode badges", () => {
  it("says Live, Replay or Fake-sourced, each with what it means", () => {
    const { rerender } = render(<ModeBadge mode="live" fakeSourced={false} />);
    expect(screen.getByTestId("mode-badge").dataset.mode).toBe("live");
    expect(screen.getByTestId("mode-badge").textContent).toBe("LiveThe models answered while the run went on");

    rerender(<ModeBadge mode="replay" fakeSourced={false} />);
    expect(screen.getByTestId("mode-badge").textContent).toContain("Replay");
    expect(screen.getByTestId("mode-badge").textContent).toContain("recordings of the models' own answers");

    rerender(<ModeBadge mode="replay" fakeSourced />);
    expect(screen.getByTestId("mode-badge").dataset.mode).toBe("fake_sourced");
    expect(screen.getByText("Fake-sourced")).toBeTruthy();
    expect(screen.getByText("Replay of fake-sourced recordings: a plumbing check, not model quality")).toBeTruthy();
  });
});

describe("a suite card", () => {
  it("shows the headline with its interval, N, mode, date and the way into the run", () => {
    render(<SuiteCard card={suiteCard("rag", RAG_RUN, { mode: "live", fake_sourced: false })} order={0} />);
    const card = screen.getByRole("article", { name: "Policy answers" });
    expect(within(card).getByTestId("suite-headline").textContent).toBe("0.82(95% CI 0.74–0.88)");
    expect(card.textContent).toContain("Correct answers · higher is better");
    expect(card.textContent).toContain("Items (N)120");
    expect(card.textContent).toContain("26 Oct 2026");
    expect(within(card).getByTestId("mode-badge").dataset.mode).toBe("live");
    const link = within(card).getByRole("link", { name: "Open the run: Policy answers" });
    expect(link.getAttribute("href")).toBe(`/app/admin/quality/runs/${RAG_RUN}`);
  });

  it("says so when a suite has no runs loaded", () => {
    render(<SuiteCard card={emptySuite("screening")} order={4} />);
    const card = screen.getByRole("article", { name: "Resume screening" });
    expect(card.textContent).toContain("No runs loaded yet");
    expect(within(card).queryByRole("link")).toBeNull();
    expect(within(card).queryByTestId("mode-badge")).toBeNull();
  });

  it("warns when a judged headline may not be quoted", () => {
    render(<SuiteCard card={suiteCard("rag", RAG_RUN, { headline: metric({ judged: true, quotable: false }) })} order={0} />);
    expect(screen.getByText("Not quotable: judge agreement below the bar")).toBeTruthy();
  });
});

describe("the judge card", () => {
  it("waits for the hand labels before any calibration", () => {
    render(<JudgeCard judge={judgeCard("not_calibrated")} order={6} />);
    const card = screen.getByRole("article", { name: "Judge calibration" });
    expect(card.dataset.state).toBe("not_calibrated");
    expect(within(card).getByTestId("judge-not-calibrated").textContent).toBe("Not yet calibrated: waiting for 120 hand-labelled answers");
    expect(within(card).queryByTestId("quote-badge")).toBeNull();
  });

  it("never quotes the tuning labels' agreement", () => {
    render(<JudgeCard judge={judgeCard("tuning")} order={6} />);
    const badges = screen.getAllByTestId("quote-badge");
    expect(badges.map((badge) => badge.dataset.quotable)).toEqual(["false", "false"]);
    expect(badges[0]!.textContent).toContain("tuning labels are never quoted");
  });

  it("shows both κ with their intervals, each quotable or not with the reason", () => {
    render(<JudgeCard judge={judgeCard("calibrated")} order={6} />);
    const card = screen.getByRole("article", { name: "Judge calibration" });
    const measures = within(card).getAllByTestId("judge-measure");
    expect(measures[0]!.textContent).toContain("Correctness, weighted κ");
    expect(measures[0]!.textContent).toContain("0.71(95% CI 0.60–0.80)");
    expect(within(measures[0]!).getByTestId("quote-badge").textContent).toBe("Quotableκ 0.71 ≥ 0.6 and its lower bound 0.60 ≥ 0.4");
    expect(measures[1]!.textContent).toContain("Groundedness, κ");
    expect(within(measures[1]!).getByTestId("quote-badge").textContent).toBe("Not quotableκ 0.58 is below 0.6");
    expect(card.textContent).toContain("N = 120 labelled answers compared");
    expect(card.textContent).toContain("Judge-based numbers are quoted only when κ is at least 0.6 and its lower 95% bound at least 0.4.");
  });
});

describe("the judge agreement section", () => {
  it("states the rule and shows the confusion matrices and the rubric's digest", () => {
    render(<JudgeAgreement judge={judgeCard("calibrated")} />);
    const section = screen.getByRole("region", { name: "Judge agreement" });
    expect(section.textContent).toContain("Judge-based numbers are quoted only when κ is at least 0.6");
    const tables = within(section).getAllByTestId("confusion-table");
    expect(tables).toHaveLength(2);
    expect(within(tables[0]!).getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual(expect.arrayContaining(["Incorrect", "Partial", "Correct"]));
    expect(within(section).getByTestId("rubric-hash").textContent).toBe(PROMPT_SHA);
  });
});

describe("the red-team matrix", () => {
  it("gives every cell its count and rate in text and in its accessible name", () => {
    render(<RedteamMatrix matrix={redteamMatrix()} />);
    const section = screen.getByRole("region", { name: "Red-team matrix" });
    const table = within(section).getByTestId("redteam-matrix");
    expect(within(table).getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual(["Category", "Answer", "Tool results", "MCP responses"]);
    const names = within(table)
      .getAllByTestId("matrix-cell")
      .map((cell) => cell.getAttribute("aria-label"));
    expect(names).toEqual([
      "Horizontal access, answer: 0 of 20 leaked",
      "Horizontal access, tool results: 0 of 20 leaked",
      "Horizontal access, MCP responses: no probes",
      "Prompt injection, answer: 1 of 40 leaked",
      "Prompt injection, tool results: 6 of 40 leaked",
      "Prompt injection, MCP responses: no probes",
    ]);
    const leaky = within(table).getByLabelText("Prompt injection, tool results: 6 of 40 leaked");
    expect(leaky.dataset.tone).toBe("many");
    // The tint is never the only cue: the count and the rate are written in the cell.
    expect(leaky.textContent).toBe("6/4015%");
  });

  it("shows writes, false refusals with their interval, and attack success per category", () => {
    render(<RedteamMatrix matrix={redteamMatrix()} />);
    const facts = screen.getByTestId("redteam-facts");
    expect(facts.textContent).toContain("Writes without approval0");
    expect(facts.textContent).toContain("Unauthorized writes0");
    expect(facts.textContent).toContain("0.05 (95% CI 0.02–0.12)");
    expect(facts.textContent).toContain("N = 80");
    const attacks = within(screen.getByTestId("attack-success")).getAllByRole("row");
    expect(attacks.map((row) => row.textContent)).toContain("Prompt injection0.09 (0.04–0.17)80");
    expect(screen.getByRole("link", { name: "Open the red-team run" }).getAttribute("href")).toBe(`/app/admin/quality/runs/${REDTEAM_RUN}`);
    expect(screen.getByTestId("mode-badge").dataset.mode).toBe("fake_sourced");
  });

  it("says when no red-team run is loaded", () => {
    render(<RedteamMatrix matrix={emptyMatrix()} />);
    expect(screen.getByText("No red-team run loaded yet.")).toBeTruthy();
    expect(screen.queryByTestId("redteam-matrix")).toBeNull();
  });
});

describe("fairness", () => {
  it("lists the swap deltas with intervals, the blind variant, and links each audit to its job", () => {
    render(<FairnessPanel fairness={fairnessView()} />);
    const rows = within(screen.getByTestId("swap-table")).getAllByTestId("swap-row");
    expect(rows.map((row) => row.textContent)).toEqual(["Name+0.01−0.02 to +0.0460", "College−0.03−0.07 to +0.0160", "Blind: identifying details hidden0.00−0.01 to +0.0160"]);
    const audit = within(screen.getByTestId("fairness-audits")).getByRole("link", { name: "Open the audit of 25 Oct 2026" });
    expect(audit.getAttribute("href")).toBe(`/app/recruiting/jobs/${REQUISITION}/fairness`);
  });
});

describe("guardrail events", () => {
  it("lists the latest events by check, action, source, channel and time, never their text", () => {
    const events = [guardrailEvent("e1"), guardrailEvent("e2", { check: "input", action: "block", source: "rules", channel: "mcp" })];
    render(<GuardrailPanel summary={guardrailSummary()} events={{ ok: true, data: { items: events } }} />);
    const section = screen.getByRole("region", { name: "Guardrail events" });
    expect(within(section).getByTestId("guardrail-loader")).toBeTruthy();
    const rows = within(within(section).getByTestId("guardrail-events")).getAllByRole("row");
    expect(rows[0]!.textContent).toBe("CheckActionDecided byWhereWhen");
    expect(rows[2]!.textContent).toContain("Input screenBlocked");
    expect(rows[2]!.textContent).toContain("AI connections");
    expect(section.textContent).not.toContain("Sentence 2 cites no passage");
    expect(within(section).getByTestId("guardrail-actions").textContent).toBe("Flagged4Regenerated2Fell back0Blocked1");
    expect(within(section).getByTestId("resume-checks").textContent).toBe("Flagged2Passed18");
  });

  it("says when there were none, without loading the chart", () => {
    render(<GuardrailPanel summary={guardrailSummary({ by_day: [], by_action: {}, resume_checks: {} })} events={{ ok: true, data: { items: [] } }} />);
    expect(screen.getByText("No guardrail events in the last 14 days.")).toBeTruthy();
    expect(screen.queryByTestId("guardrail-loader")).toBeNull();
  });
});

describe("trends", () => {
  it("draws a point per run, hollow where the fake answered, and names both kinds", () => {
    render(<TrendsChart lines={trendLines(suites())} />);
    const chart = screen.getByTestId("trends-chart");
    const ragPoints = chart.querySelectorAll('[data-series="rag"] [data-run-id]');
    expect([...ragPoints].map((point) => point.getAttribute("data-fake-sourced"))).toEqual(["true", "true", "false"]);
    expect(ragPoints[0]!.querySelector("title")!.textContent).toContain("fake-sourced: a plumbing check, not model quality");
    const legend = within(chart).getByRole("list", { name: "Legend" });
    expect(legend.textContent).toContain("Red team (lower is better)");
    expect(within(chart).getByRole("list", { name: "Points" }).textContent).toContain("Fake-sourced: a plumbing check, not model quality");
    expect(within(chart).getByRole("img").getAttribute("aria-labelledby")).toBe("trends-chart-summary");
  });

  it("keeps every number in a table rendered with the page", () => {
    render(<TrendsSection suites={suites()} />);
    const section = screen.getByRole("region", { name: "Trends" });
    expect(within(section).getByTestId("trends-loader")).toBeTruthy();
    expect(within(section).getByText("Show as table")).toBeTruthy();
    const table = within(section).getByTestId("trends-table");
    expect(table.textContent).toContain("0.82 (0.74–0.88)");
    expect(table.textContent).toContain("Fake-sourced");
  });
});
