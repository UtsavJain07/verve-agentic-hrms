"use client";

import { useRef, type ReactNode } from "react";
import { AnimatePresence } from "motion/react";

import type { ExitWay } from "./approval-card";

/**
 * The top card with the rest of the queue peeking out beneath it. The cards
 * behind are drawn only (the queue list names them), and when the top card
 * leaves, focus moves to the one that takes its place if it was on the card.
 */
export function CardStack({ count, exitWay, children }: { count: number; exitWay: ExitWay; children: ReactNode }) {
  const stack = useRef<HTMLDivElement>(null);

  function refocus() {
    const focused = document.activeElement;
    if (focused === null || focused === document.body) {
      stack.current?.querySelector<HTMLElement>("[data-testid='approval-card']")?.focus();
    }
  }

  return (
    // The clip keeps a card thrown off the stack from widening the page; the padding keeps the shadows.
    <div ref={stack} className="relative -mx-3 overflow-x-clip px-3 pb-6">
      {count > 2 && <div aria-hidden className="absolute inset-x-9 top-6 bottom-0 rounded-card border border-grout bg-surface-2/70" />}
      {count > 1 && <div aria-hidden className="absolute inset-x-6 top-3 bottom-3 rounded-card border border-grout bg-surface-2" />}
      <AnimatePresence mode="popLayout" initial={false} custom={exitWay} onExitComplete={refocus}>
        {children}
      </AnimatePresence>
    </div>
  );
}
