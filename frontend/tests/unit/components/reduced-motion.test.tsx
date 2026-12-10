import { act, render, renderHook, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { MAX_STAGGERED_ITEMS, enterTileProps, lockInVariants, staggerDelay } from "@/components/motion/presets";
import { REDUCED_MOTION_QUERY, useReducedMotion } from "@/components/motion/reduced-motion";
import { MosaicBackground } from "@/components/verve/mosaic-background";

import { setMediaQuery } from "../../support/media";

const MOVEMENT = ["x", "y", "rotate", "scale"];

/** The properties a variant animates, whether it is an object or a function of the item index. */
function animatedProperties(variant: unknown): string[] {
  const target = typeof variant === "function" ? (variant as (index: number) => object)(3) : variant;
  return Object.keys(target as object).filter((key) => key !== "transition");
}

describe("useReducedMotion", () => {
  it("follows the operating-system setting, live", () => {
    const { result } = renderHook(() => useReducedMotion());
    expect(result.current).toBe(false);
    act(() => setMediaQuery(REDUCED_MOTION_QUERY, true));
    expect(result.current).toBe(true);
  });
});

describe("motion presets", () => {
  it("only fades under reduced motion: nothing moves, turns or scales", () => {
    for (const variant of Object.values(lockInVariants(true))) {
      expect(animatedProperties(variant).filter((key) => MOVEMENT.includes(key))).toEqual([]);
    }
  });

  it("moves tiles into place with full motion", () => {
    const variants = lockInVariants(false);
    expect(animatedProperties(variants.hidden)).toEqual(expect.arrayContaining(["y", "rotate", "scale"]));
    expect(animatedProperties(variants.locked)).toEqual(expect.arrayContaining(["y", "rotate", "scale"]));
  });

  it("staggers at most twelve items, 30 ms apart", () => {
    expect(staggerDelay(1)).toBeCloseTo(0.03);
    expect(staggerDelay(MAX_STAGGERED_ITEMS - 1)).toBeCloseTo(0.33);
    expect(staggerDelay(MAX_STAGGERED_ITEMS)).toBe(0);
    expect(enterTileProps(0)).toEqual({ className: "enter-tile", style: { "--stagger": 0 } });
    expect(enterTileProps(MAX_STAGGERED_ITEMS)).toEqual({});
  });
});

describe("MosaicBackground", () => {
  it("is decorative and waits for the page to settle before drawing", () => {
    render(<MosaicBackground />);
    const field = screen.getByTestId("mosaic-background");
    expect(field.getAttribute("aria-hidden")).toBe("true");
    expect(field.getAttribute("data-state")).toBe("idle");
  });

  it("draws one still frame under reduced motion", async () => {
    setMediaQuery(REDUCED_MOTION_QUERY, true);
    render(<MosaicBackground />);
    await waitFor(() => expect(screen.getByTestId("mosaic-background").getAttribute("data-state")).toBe("static"));
  });

  it("animates otherwise, and stops when the user turns on reduced motion", async () => {
    render(<MosaicBackground />);
    const field = screen.getByTestId("mosaic-background");
    await waitFor(() => expect(field.getAttribute("data-state")).toBe("running"));

    act(() => setMediaQuery(REDUCED_MOTION_QUERY, true));
    expect(field.getAttribute("data-state")).toBe("static");
  });
});
