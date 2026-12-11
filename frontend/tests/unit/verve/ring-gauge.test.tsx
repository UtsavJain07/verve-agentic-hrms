import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { RingGauge } from "@/components/verve/ring-gauge";
import { circumference, ringSweep } from "@/components/verve/ring-geometry";

describe("ringSweep", () => {
  it("fills only the first half for values up to half", () => {
    expect(ringSweep(2, 8)).toEqual({ fraction: 0.25, first: { from: -180, to: -90 }, second: null, firstShare: 1 });
    expect(ringSweep(4, 8).second).toBeNull();
  });

  it("turns the second half after the first, at the same speed", () => {
    const sweep = ringSweep(6, 8);
    expect(sweep.first).toEqual({ from: -180, to: 0 });
    expect(sweep.second).toEqual({ from: 0, to: 90 });
    expect(sweep.firstShare).toBeCloseTo(2 / 3);
  });

  it("clamps values outside the ring, and draws nothing against a max of zero", () => {
    expect(ringSweep(12, 8).fraction).toBe(1);
    expect(ringSweep(-1, 8).fraction).toBe(0);
    expect(ringSweep(3, 0).fraction).toBe(0);
    expect(ringSweep(Number.NaN, 8).fraction).toBe(0);
  });

  it("knows a circle's length", () => {
    expect(circumference(42)).toBeCloseTo(263.89, 2);
  });
});

describe("RingGauge", () => {
  it("shows its value in words and keeps the drawing away from screen readers", () => {
    const { container } = render(
      <RingGauge value={6} max={8}>
        <span>6 days left</span>
      </RingGauge>,
    );
    expect(screen.getByText("6 days left")).toBeTruthy();
    expect(container.querySelector("svg")?.getAttribute("aria-hidden")).toBe("true");
  });

  it("draws a second arc only past half, and gives each ring its own clip paths", () => {
    const { container } = render(
      <>
        <RingGauge value={6} max={8} />
        <RingGauge value={2} max={8} />
      </>,
    );
    const [over, under] = [...container.querySelectorAll("svg")];
    const clipIds = [...container.querySelectorAll("clipPath")].map((clip) => clip.id);
    expect(new Set(clipIds).size).toBe(clipIds.length);
    expect(over!.querySelectorAll("g[clip-path]")).toHaveLength(2);
    expect(under!.querySelectorAll("g[clip-path]")).toHaveLength(1);
  });

  it("draws only the track for an empty ring", () => {
    const { container } = render(<RingGauge value={0} max={8} />);
    expect(container.querySelectorAll("circle")).toHaveLength(1);
  });
});
