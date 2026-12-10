import { describe, expect, it } from "vitest";

import {
  PITCH,
  POINTER_RADIUS,
  cellAt,
  hash2,
  pointerInfluence,
  shimmer,
  travelAt,
  visibleRange,
} from "@/components/verve/mosaic-field";

describe("mosaic field", () => {
  it("hashes grid positions deterministically into [0, 1)", () => {
    for (let col = -20; col <= 20; col += 1) {
      const value = hash2(col, col * 3 - 7);
      expect(value).toBe(hash2(col, col * 3 - 7));
      expect(value).toBeGreaterThanOrEqual(0);
      expect(value).toBeLessThan(1);
    }
    expect(hash2(1, 2)).not.toBe(hash2(2, 1));
  });

  it("gives every cell a stable look, so tiles keep their colour while drifting", () => {
    expect(cellAt(12, -4)).toEqual(cellAt(12, -4));
  });

  it("fills roughly half the cells, mostly with neutral tiles", () => {
    const cells = Array.from({ length: 4000 }, (_, index) => cellAt(index % 80, Math.floor(index / 80)));
    const lit = cells.filter((cell) => cell.lit);
    const tinted = lit.filter((cell) => cell.hue !== null);
    expect(lit.length / cells.length).toBeGreaterThan(0.45);
    expect(lit.length / cells.length).toBeLessThan(0.65);
    expect(tinted.length / lit.length).toBeLessThan(0.3);
    expect(tinted.every((cell) => cell.hue !== null && cell.hue >= 0 && cell.hue < 8)).toBe(true);
  });

  it("keeps shimmer between 70% and 100% of a tile's resting opacity", () => {
    const cell = { lit: true, hue: null, alpha: 0.5, phase: 0.25 };
    for (let seconds = 0; seconds < 20; seconds += 0.37) {
      expect(shimmer(cell, seconds)).toBeGreaterThanOrEqual(0.35 - 1e-9);
      expect(shimmer(cell, seconds)).toBeLessThanOrEqual(0.5 + 1e-9);
    }
  });

  it("pulls hardest under the cursor and not at all beyond its reach", () => {
    expect(pointerInfluence(0)).toBe(1);
    expect(pointerInfluence(POINTER_RADIUS)).toBe(0);
    expect(pointerInfluence(POINTER_RADIUS * 2)).toBe(0);
    expect(pointerInfluence(POINTER_RADIUS / 4)).toBeGreaterThan(pointerInfluence(POINTER_RADIUS / 2));
  });

  it("covers the whole viewport wherever the field has drifted", () => {
    for (const seconds of [0, 3.5, 600]) {
      const travel = travelAt(seconds);
      const range = visibleRange(1280, 720, travel.x, travel.y);
      expect(range.firstCol * PITCH + travel.x).toBeLessThanOrEqual(0);
      expect((range.lastCol + 1) * PITCH + travel.x).toBeGreaterThanOrEqual(1280);
      expect(range.firstRow * PITCH + travel.y).toBeLessThanOrEqual(0);
      expect((range.lastRow + 1) * PITCH + travel.y).toBeGreaterThanOrEqual(720);
    }
  });
});
