"use client";

import { m } from "motion/react";

import { lockInVariants } from "@/components/motion/presets";
import { useReducedMotion } from "@/components/motion/reduced-motion";
import { cn } from "@/lib/utils";

/** How many tiles stand for the chain; enough to read as a sequence, few enough to stagger quickly. */
export const CHAIN_TILES = 12;

type ChainState =
  | { kind: "idle" }
  | { kind: "checking" }
  /** `broken`: the tile of the first failing event, or null when the chain holds. */
  | { kind: "done"; broken: number | null };

/**
 * The hash chain drawn as a row of tiles. Before a check they are empty
 * slots; while it runs they shimmer; then they drop in and lock into place
 * one after another. When the chain is broken, the tiles lock up to the
 * failing event, that tile is left sitting loose, and the ones after it stay
 * unverified. Decorative: the verdict next to it says the same in words.
 */
export function ChainTiles({ state }: { state: ChainState }) {
  const reducedMotion = useReducedMotion();
  const variants = lockInVariants(reducedMotion);
  const slots = Array.from({ length: CHAIN_TILES }, (_, index) => index);
  const tile = "size-5 shrink-0 rounded-[5px] sm:size-6";

  if (state.kind !== "done") {
    return (
      <div aria-hidden className="flex gap-1.5">
        {slots.map((index) => (
          <span
            key={index}
            className={cn(tile, state.kind === "checking" ? "skeleton-shimmer" : "border border-dashed border-grout-strong")}
          />
        ))}
      </div>
    );
  }

  const { broken } = state;
  return (
    <div aria-hidden className="flex gap-1.5">
      {slots.map((index) => {
        const isBroken = broken === index;
        const unverified = broken !== null && index > broken;
        return (
          <m.span
            key={index}
            className={cn(
              tile,
              "shadow-glaze",
              isBroken ? "bg-vermilion" : unverified ? "border border-dashed border-grout-strong bg-surface-3" : "bg-jade",
            )}
            variants={variants}
            initial="hidden"
            animate={isBroken ? "loose" : "locked"}
            custom={index}
          />
        );
      })}
    </div>
  );
}
