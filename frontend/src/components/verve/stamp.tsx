"use client";

import { m } from "motion/react";

import { springs } from "@/components/motion/presets";
import type { Decision } from "@/lib/api/types";
import { cn } from "@/lib/utils";

const LOOK: Record<Decision, { text: string; className: string }> = {
  approve: { text: "Approved", className: "border-jade text-jade" },
  reject: { text: "Rejected", className: "border-vermilion text-vermilion" },
};

/**
 * The rubber stamp that lands on a decided card: it drops from above at a
 * steep angle and springs flat to a slight tilt, like ink on paper. With
 * reduced motion it simply fades in. Decorative: the decision is announced
 * in words elsewhere.
 */
export function Stamp({ decision, className }: { decision: Decision; className?: string }) {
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
        "pointer-events-none absolute top-1/2 left-1/2 z-10 -mt-8 -ml-28 flex h-16 w-56 items-center justify-center rounded-tile border-4 bg-surface-1/85 font-display text-3xl tracking-[0.2em] uppercase shadow-glaze",
        look.className,
        className,
      )}
    >
      {look.text}
    </m.span>
  );
}
