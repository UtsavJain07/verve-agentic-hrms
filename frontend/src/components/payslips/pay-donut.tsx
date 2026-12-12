import { useId, type CSSProperties, type ReactNode } from "react";

import palette from "@/components/payroll/pay-palette.module.css";
import { donutGeometry, type DonutPiece } from "@/lib/payroll/donut";
import { addMoney, formatRupees, shareOf, toAmount } from "@/lib/payroll/money";
import type { PayPart } from "@/lib/payroll/payslip";
import { roleColor } from "@/lib/payroll/roles";
import { cn } from "@/lib/utils";

import styles from "./pay-donut.module.css";

const SIZES = {
  md: "size-36",
  lg: "size-44",
} as const;

/** The sweep takes the hero duration, as the other first-view animations do. */
const SWEEP_MS = 900;
const RADIUS = 40;
const STROKE = 13;
const LENGTH = 2 * Math.PI * RADIUS;
const EASE_OUT = "cubic-bezier(0.22, 1, 0.36, 1)";

interface PayDonutProps {
  /** The parts, such as net pay and each deduction, in the order the ring shows them. */
  parts: readonly PayPart[];
  /** What the parts add up to, such as "Gross pay". */
  wholeLabel: string;
  /** Names the table for screen readers, such as "Where October 2026's gross pay went". */
  caption: string;
  size?: keyof typeof SIZES;
  /** Shows the legend beside the ring; the table is there either way. */
  legend?: boolean;
  /** What sits in the middle of the ring. */
  children?: ReactNode;
  className?: string;
}

function pieceStyle(piece: DonutPiece): CSSProperties {
  return {
    "--from": `${piece.from}deg`,
    "--to": `${piece.to}deg`,
    "--delay": `${piece.startShare * SWEEP_MS}ms`,
    "--duration": `${Math.max(piece.durationShare * SWEEP_MS, 1)}ms`,
    "--easing": piece.last ? EASE_OUT : "linear",
  };
}

/**
 * A whole split into parts as a ring, with a small surface gap between
 * parts. The ring sweeps in clockwise from 12 o'clock when it appears (CSS
 * only: transform and opacity), and with reduced motion it simply fades in.
 * The drawing and the legend are for the eye; screen readers get a table
 * with every part's amount and share.
 */
export function PayDonut({ parts, wholeLabel, caption, size = "md", legend = true, children, className }: PayDonutProps) {
  // Each donut's clip paths need ids of their own; useId works on the server and in the browser.
  const id = useId();
  const geometry = donutGeometry(parts.map((part) => ({ id: part.id, value: toAmount(part.amount) })));
  const roles = new Map(parts.map((part) => [part.id, part.role]));
  const whole = addMoney(...parts.map((part) => part.amount));
  const shown = parts.filter((part) => toAmount(part.amount) > 0);

  return (
    <figure className={cn(palette.palette, "flex flex-wrap items-center gap-x-8 gap-y-5", className)} data-testid="pay-donut">
      <div className={cn("relative grid shrink-0 place-items-center", SIZES[size])}>
        <svg aria-hidden viewBox="0 0 100 100" className={cn("absolute inset-0 size-full", styles.ring)}>
          <defs>
            {geometry.pieces.map((piece, index) => (
              <clipPath key={index} id={`${id}-clip-${index}`}>
                <rect x="0" y="50" width="100" height="50" transform={`rotate(${piece.clipStart} 50 50)`} />
              </clipPath>
            ))}
          </defs>
          <g transform="rotate(-90 50 50)" fill="none" strokeWidth={STROKE}>
            {geometry.total === 0 && <circle cx="50" cy="50" r={RADIUS} className="stroke-surface-3" />}
            {geometry.pieces.map((piece, index) => (
              <g key={index} clipPath={`url(#${id}-clip-${index})`}>
                <circle
                  cx="50"
                  cy="50"
                  r={RADIUS}
                  stroke={roleColor(roles.get(piece.id) ?? "other")}
                  strokeDasharray={`${LENGTH / 2} ${LENGTH}`}
                  className={styles.piece}
                  style={pieceStyle(piece)}
                />
              </g>
            ))}
            {geometry.arcs.map((arc) => (
              <circle
                key={arc.id}
                data-part={arc.id}
                cx="50"
                cy="50"
                r={RADIUS}
                stroke={roleColor(roles.get(arc.id) ?? "other")}
                strokeDasharray={`${(arc.sweep / 360) * LENGTH} ${LENGTH}`}
                transform={`rotate(${arc.start} 50 50)`}
                className={styles.final}
                style={{ "--settle-at": `${SWEEP_MS}ms` }}
              />
            ))}
          </g>
        </svg>
        <div className="relative flex flex-col items-center px-4 text-center">{children}</div>
      </div>

      {legend && (
        <ul aria-hidden className="flex min-w-48 flex-1 flex-col gap-2">
          {shown.map((part) => (
            <li key={part.id} className="grid grid-cols-[0.75rem_minmax(0,1fr)_auto] items-center gap-x-3 text-md">
              <span className="size-3 rounded-[3px]" style={{ backgroundColor: roleColor(part.role) }} />
              <span className="truncate text-fg">{part.label}</span>
              <span className="text-right text-fg tabular-nums">
                {formatRupees(part.amount)}
                <span className="ml-2 inline-block w-10 text-fg-muted">{shareOf(part.amount, whole)}</span>
              </span>
            </li>
          ))}
        </ul>
      )}

      <table className="sr-only">
        <caption>{caption}</caption>
        <thead>
          <tr>
            <th scope="col">Part</th>
            <th scope="col">Amount</th>
            <th scope="col">Share of {wholeLabel.toLowerCase()}</th>
          </tr>
        </thead>
        <tbody>
          {shown.map((part) => (
            <tr key={part.id}>
              <th scope="row">{part.label}</th>
              <td>{formatRupees(part.amount, { paise: true })}</td>
              <td>{shareOf(part.amount, whole)}</td>
            </tr>
          ))}
        </tbody>
        <tfoot>
          <tr>
            <th scope="row">{wholeLabel}</th>
            <td>{formatRupees(whole, { paise: true })}</td>
            <td>100%</td>
          </tr>
        </tfoot>
      </table>
    </figure>
  );
}
