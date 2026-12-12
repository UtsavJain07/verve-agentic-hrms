import { cn } from "@/lib/utils";

import styles from "./okr-bar.module.css";

interface OkrBarProps {
  /** Percent, 0–100. */
  value: number;
  size?: "sm" | "md";
  /** This bar's place in a list, so neighbouring bars grow one after another. */
  stagger?: number;
  className?: string;
}

/**
 * How far a goal or key result has come, as a bar that grows from the left.
 * Decorative: the percentage is always written next to it, and that text is
 * what screen readers read.
 */
export function OkrBar({ value, size = "md", stagger = 0, className }: OkrBarProps) {
  const clamped = Math.min(100, Math.max(0, value));
  return (
    <span
      aria-hidden
      data-testid="okr-bar"
      data-progress={clamped}
      className={cn("block w-full", styles.track, clamped >= 100 && styles.done, size === "sm" ? "h-1.5" : "h-2.5", className)}
    >
      <span className={styles.fill} style={{ "--progress": clamped / 100, "--stagger": Math.min(stagger, 11) }} />
    </span>
  );
}
