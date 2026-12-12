"use client";

import { m } from "motion/react";

import { springs } from "@/components/motion/presets";
import type { Decision } from "@/lib/api/types";
import { cn } from "@/lib/utils";

/** What a stamp says: an approval's decision, or a payroll run made final. */
export type StampMark = Decision | "finalize";

const LOOK: Record<StampMark, { text: string; className: string }> = {
  approve: { text: "Approved", className: "-ml-28 w-56 border-4 border-jade text-jade" },
  reject: { text: "Rejected", className: "-ml-28 w-56 border-4 border-vermilion text-vermilion" },
  // A seal more than a verdict: wider for the longer word, with a double rule like an official stamp.
  finalize: { text: "Finalized", className: "-ml-36 w-72 border-[6px] border-double border-jade text-jade" },
};

/**
 * The rubber stamp that lands on a decided card, or on a payroll run once it
 * is finalized: it drops from above at a steep angle and springs flat to a
 * slight tilt, like ink on paper. With reduced motion it simply fades in.
 * Decorative: the outcome is announced in words elsewhere.
 */
export function Stamp({ decision, className }: { decision: StampMark; className?: string }) {
  const look = LOOK[decision];
  return (
    <m.span
      aria-hidden
      data-testid="stamp"
      data-decision={decision}
      initial={{ opacity: 0, scale: 1.9, rotate: -22 }}
      animate={{ opacity: 1, scale: 1, rotate: -8 }}
      transition={springs.snappy}
      className={cn(
        "pointer-events-none absolute top-1/2 left-1/2 z-10 -mt-8 flex h-16 items-center justify-center rounded-tile bg-surface-1/85 font-display text-3xl tracking-[0.2em] whitespace-nowrap uppercase shadow-glaze",
        look.className,
        className,
      )}
    >
      {look.text}
    </m.span>
  );
}
