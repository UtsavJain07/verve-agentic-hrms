import { describe, expect, it } from "vitest";

import {
  classShares,
  formatCount,
  formatNeurons,
  formatUsd,
  gaugeTone,
  isChatModel,
  percentOf,
  recordSourceNote,
  reserveTick,
  USAGE_REFRESH_MS,
  usageOptions,
} from "@/lib/ai/usage";

import { modelUsage } from "../../support/ask";

describe("the usage card's numbers", () => {
  it("tells chat models, which have daily limits, from the rest", () => {
    expect(isChatModel(modelUsage("openai/gpt-oss-120b"))).toBe(true);
    expect(isChatModel(modelUsage("@cf/baai/bge-small-en-v1.5", { limits: { rpm: 3000 } }))).toBe(false);
    expect(isChatModel(modelUsage("fake/extractive-v1", { limits: {} }))).toBe(false);
  });

  it("colours a gauge by where the day's use stands against the reserve", () => {
    expect(gaugeTone(100, 1000, 0.4)).toBe("jade");
    expect(gaugeTone(600, 1000, 0.4)).toBe("marigold");
    expect(gaugeTone(900, 1000, 0.4)).toBe("vermilion");
    expect(gaugeTone(50, null, 0.4)).toBe("jade");
  });

  it("writes the share of a limit used", () => {
    expect(percentOf(312, 1000)).toBe("31%");
    expect(percentOf(2, 1000)).toBe("<1%");
    expect(percentOf(0, 1000)).toBe("0%");
    expect(percentOf(1200, 1000)).toBe("100%");
    expect(percentOf(5, null)).toBe("–");
  });

  it("marks the reserve where background and evaluation calls stop, clockwise from 12 o'clock", () => {
    // At the top of the ring, the mark runs straight up across it.
    expect(reserveTick(0)).toEqual({ x1: 50, y1: 14.5, x2: 50, y2: 1.5 });
    // A quarter of the way round, it crosses at 3 o'clock.
    expect(reserveTick(0.25)).toEqual({ x1: 85.5, y1: 50, x2: 98.5, y2: 50 });
    // 60%: past 6 o'clock, on the left half, above the middle.
    const tick = reserveTick(0.6);
    expect(tick.x1).toBeLessThan(50);
    expect(tick.y1).toBeGreaterThan(50);
  });

  it("splits a day's calls by class, the known classes first", () => {
    expect(classShares({ eval: 2, interactive: 6, background: 2, probe: 0 })).toEqual([
      { budgetClass: "interactive", label: "Interactive", count: 6, share: 0.6 },
      { budgetClass: "background", label: "Background", count: 2, share: 0.2 },
      { budgetClass: "eval", label: "Evaluation", count: 2, share: 0.2 },
      { budgetClass: "probe", label: "probe", count: 0, share: 0 },
    ]);
    expect(classShares({}).map((share) => share.share)).toEqual([0, 0, 0]);
  });

  it("writes counts, neurons and money", () => {
    expect(formatCount(200000)).toBe("2,00,000");
    expect(formatNeurons(6512.25)).toBe("6,512.3");
    expect(formatUsd(0.0123)).toBe("$0.012");
    expect(formatUsd(3.456)).toBe("$3.46");
    expect(formatUsd(0)).toBe("$0.00");
  });

  it("says who answers calls not recorded yet, only while recording", () => {
    expect(recordSourceNote("record", "live")).toBe("Calls not recorded yet go to the providers.");
    expect(recordSourceNote("replay_or_record", "fake")).toBe("Calls not recorded yet go to the stand-in models.");
    expect(recordSourceNote("replay", "live")).toBeNull();
  });

  it("asks again every 30 seconds", () => {
    expect(USAGE_REFRESH_MS).toBe(30_000);
    expect(usageOptions().refetchInterval).toBe(30_000);
    expect(usageOptions().queryKey).toEqual(["ai", "usage"]);
  });
});
