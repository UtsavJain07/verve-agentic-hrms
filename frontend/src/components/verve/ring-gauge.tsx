import { useId, type CSSProperties, type ReactNode } from "react";

import { cn } from "@/lib/utils";

import { circumference, ringSweep } from "./ring-geometry";
import styles from "./ring-gauge.module.css";

/** Ring colours: Verve's accents. Full class strings, so Tailwind finds them. */
const TONES = {
  terracotta: "text-terracotta",
  jade: "text-jade",
  marigold: "text-marigold",
  vermilion: "text-vermilion",
} as const;

export type RingTone = keyof typeof TONES;

const SIZES = {
  sm: "size-16",
  md: "size-28",
  lg: "size-40",
} as const;

/** The sweep takes the hero duration, as the other first-view animations do. */
const SWEEP_MS = 900;
const RADIUS = 42;
const STROKE = 9;

interface RingGaugeProps {
  value: number;
  max: number;
  size?: keyof typeof SIZES;
  tone?: RingTone;
  /** Position in a row of rings: each starts 60 ms after the one before. */
  order?: number;
  /** What sits in the middle of the ring, usually the value in words. */
  children?: ReactNode;
  className?: string;
}

/**
 * A ring that fills up to `value` out of `max`, sweeping clockwise from
 * 12 o'clock when it first appears. It is SVG and CSS only, so it renders on
 * the server and costs no script. The ring itself is decorative: the value is
 * always written out in `children` or next to it.
 */
export function RingGauge({ value, max, size = "md", tone = "terracotta", order = 0, children, className }: RingGaugeProps) {
  // Each ring's clip paths need ids of their own; useId works on the server and in the browser.
  const id = useId();
  const sweep = ringSweep(value, max);
  const length = circumference(RADIUS);
  const delay = order * 60;
  const firstMs = SWEEP_MS * sweep.firstShare;
  const half = `${length / 2} ${length}`;

  const arcStyle = (part: { from: number; to: number }, startMs: number, durationMs: number, easing: string): CSSProperties => ({
    "--from": `${part.from}deg`,
    "--to": `${part.to}deg`,
    "--delay": `${startMs}ms`,
    "--duration": `${Math.max(durationMs, 1)}ms`,
    "--easing": easing,
  });

  return (
    <div className={cn("relative grid shrink-0 place-items-center", SIZES[size], className)}>
      <svg aria-hidden viewBox="0 0 100 100" className={cn("absolute inset-0 size-full", styles.ring, TONES[tone])}>
        <defs>
          {/* The ring's two halves, in the rotated frame where 12 o'clock is "right". */}
          <clipPath id={`${id}-first`}>
            <rect x="0" y="50" width="100" height="50" />
          </clipPath>
          <clipPath id={`${id}-second`}>
            <rect x="0" y="0" width="100" height="50" />
          </clipPath>
        </defs>
        <g transform="rotate(-90 50 50)" fill="none" strokeWidth={STROKE}>
          <circle cx="50" cy="50" r={RADIUS} className="stroke-surface-3" />
          {sweep.fraction > 0 && (
            <>
              <g clipPath={`url(#${id}-first)`}>
                <circle
                  cx="50"
                  cy="50"
                  r={RADIUS}
                  stroke="currentColor"
                  strokeDasharray={half}
                  className={styles.arc}
                  style={arcStyle(sweep.first, delay, firstMs, sweep.second ? "linear" : "var(--ease-soft)")}
                />
              </g>
              {sweep.second && (
                <g clipPath={`url(#${id}-second)`}>
                  <circle
                    cx="50"
                    cy="50"
                    r={RADIUS}
                    stroke="currentColor"
                    strokeDasharray={half}
                    className={styles.arc}
                    style={arcStyle(sweep.second, delay + firstMs, SWEEP_MS - firstMs, "cubic-bezier(0.22, 1, 0.36, 1)")}
                  />
                </g>
              )}
              <circle
                cx="50"
                cy="50"
                r={RADIUS}
                stroke="currentColor"
                strokeDasharray={`${sweep.fraction * length} ${length}`}
                className={styles.final}
                style={{ "--settle-at": `${delay + SWEEP_MS}ms` }}
              />
            </>
          )}
        </g>
      </svg>
      <div className="relative flex flex-col items-center text-center">{children}</div>
    </div>
  );
}
