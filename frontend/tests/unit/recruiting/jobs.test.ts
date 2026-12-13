import { describe, expect, it } from "vitest";

import { EMPTY_BAR_HEIGHT, FUNNEL_BOX, MIN_BAR_HEIGHT, funnelBarLabel, funnelBarPath, funnelBars, funnelLabel, funnelTotal } from "@/lib/recruiting/funnel";
import { toJobSummary, toRequisitionView } from "@/lib/recruiting/mappers";
import { REQUISITION_STATUSES, daysOpen, hasPipeline, hiredText, openForText, requisitionStep } from "@/lib/recruiting/requisitions";

import { TODAY, jobSource, requisitionSource } from "../../support/recruiting";

describe("the funnel sparkline", () => {
  const counts = { applied: 8, screening: 4, interview: 2, offer: 1, hired: 0 };

  it("draws five bars, Applied to Hired, as tall as their counts against the fullest stage", () => {
    const bars = funnelBars(counts);
    expect(bars.map((bar) => bar.stage)).toEqual(["applied", "screening", "interview", "offer", "hired"]);
    expect(bars.map((bar) => bar.x)).toEqual([0, 16, 32, 48, 64]);
    expect(bars.every((bar) => bar.width === 12)).toBe(true);
    expect(bars.map((bar) => bar.height)).toEqual([28, 14, 7, MIN_BAR_HEIGHT, EMPTY_BAR_HEIGHT]);
    // Every bar stands on the bottom edge.
    expect(bars.every((bar) => bar.y + bar.height === FUNNEL_BOX.height)).toBe(true);
  });

  it("keeps one person visible next to many, and nobody as a stub", () => {
    const bars = funnelBars({ applied: 40, screening: 1, interview: 0, offer: 0, hired: 0 });
    expect(bars[1]?.height).toBe(MIN_BAR_HEIGHT);
    expect(bars[2]?.height).toBe(EMPTY_BAR_HEIGHT);
  });

  it("draws an empty job as five stubs, without dividing by zero", () => {
    const bars = funnelBars({ applied: 0, screening: 0, interview: 0, offer: 0, hired: 0 });
    expect(bars.map((bar) => bar.height)).toEqual(Array(5).fill(EMPTY_BAR_HEIGHT));
    expect(bars.every((bar) => Number.isFinite(bar.y))).toBe(true);
  });

  it("fits any drawing box", () => {
    const bars = funnelBars(counts, { width: 100, height: 40, gap: 5 });
    expect(bars.at(-1)?.x).toBe(84);
    expect(bars[0]?.height).toBe(40);
  });

  it("rounds each bar at its top and keeps it square on the baseline", () => {
    expect(funnelBarPath({ x: 16, y: 14, width: 12, height: 14 })).toBe("M16 28V16A2 2 0 0 1 18 14H26A2 2 0 0 1 28 16V28Z");
    // A stub is lower than the corner, so the corner shrinks to fit it.
    expect(funnelBarPath({ x: 64, y: 26.5, width: 12, height: 1.5 })).toBe("M64 28V28A1.5 1.5 0 0 1 65.5 26.5H74.5A1.5 1.5 0 0 1 76 28V28Z");
  });

  it("names each bar's stage and count for its tooltip", () => {
    expect(funnelBars(counts).map(funnelBarLabel)).toEqual(["Applied: 8", "Screening: 4", "Interview: 2", "Offer: 1", "Hired: 0"]);
  });

  it("says the counts in words", () => {
    expect(funnelLabel(counts)).toBe("Candidates by stage: 8 applied, 4 in screening, 2 interviewing, 1 with an offer, none hired.");
    expect(funnelLabel({ applied: 0, screening: 0, interview: 0, offer: 0, hired: 0 })).toBe("No candidates yet.");
    expect(funnelTotal(counts)).toBe(15);
  });
});

describe("a job's status", () => {
  it("shows on hold at Open, and a closed job as finished", () => {
    expect(requisitionStep("draft")).toEqual({ current: "draft", complete: false, onHold: false });
    expect(requisitionStep("pending_approval")).toEqual({ current: "pending_approval", complete: false, onHold: false });
    expect(requisitionStep("on_hold")).toEqual({ current: "open", complete: false, onHold: true });
    expect(requisitionStep("closed")).toEqual({ current: "closed", complete: true, onHold: false });
  });

  it("has a board once approved", () => {
    expect(REQUISITION_STATUSES.map(hasPipeline)).toEqual([false, false, true, true, true]);
  });
});

describe("how long a job has been open", () => {
  it("counts company days from opening until today, or until it closed", () => {
    const open = toJobSummary(jobSource("req-1"));
    expect(daysOpen(open, TODAY)).toBe(20);
    expect(openForText(open, TODAY)).toBe("Open 20 days");

    const closed = toRequisitionView(requisitionSource({ status: "closed", closed_at: "2026-11-21T10:00:00Z" }));
    expect(openForText(closed, TODAY)).toBe("Was open 1 day");
    // The jobs list does not say when a job closed, so its card says when it opened.
    expect(openForText(toJobSummary(jobSource("req-2", { status: "closed" })), TODAY)).toBe("Opened 20 Nov 2026");

    // 20:00 UTC on the 9th is already the 10th in the office.
    const today = toJobSummary(jobSource("req-3", { opened_at: "2026-12-09T20:00:00Z" }));
    expect(openForText(today, TODAY)).toBe("Opened today");
  });

  it("says why a job that never opened has no count", () => {
    expect(openForText(toJobSummary(jobSource("req-4", { status: "draft", opened_at: null })), TODAY)).toBe("Not open yet");
    expect(openForText(toJobSummary(jobSource("req-5", { status: "pending_approval", opened_at: null })), TODAY)).toBe("Not open until approved");
    expect(daysOpen(toJobSummary(jobSource("req-6", { status: "draft", opened_at: null })), TODAY)).toBeNull();
  });

  it("says how many of its openings are filled", () => {
    expect(hiredText(toJobSummary(jobSource("req-7", { hired_count: 1, openings: 3 })))).toBe("1 of 3 hired");
  });
});
