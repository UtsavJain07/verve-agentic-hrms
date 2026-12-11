"use client";

import { AnimatePresence, m } from "motion/react";

import { springs } from "@/components/motion/presets";

/**
 * How many requests wait, in a chip that ticks: the old number drops away as
 * the new one arrives. With reduced motion the numbers cross-fade.
 */
export function InboxCount({ value }: { value: number | undefined }) {
  return (
    <span
      data-testid="inbox-count"
      data-count={value ?? ""}
      className="relative inline-flex h-6 min-w-6 items-center justify-center overflow-hidden rounded-chip bg-terracotta/15 px-1.5 text-xs font-semibold text-fg tabular-nums"
    >
      <AnimatePresence initial={false} mode="popLayout">
        <m.span key={value ?? "unknown"} initial={{ y: "-110%", opacity: 0 }} animate={{ y: 0, opacity: 1 }} exit={{ y: "110%", opacity: 0 }} transition={springs.snappy}>
          {value ?? "–"}
        </m.span>
      </AnimatePresence>
    </span>
  );
}
