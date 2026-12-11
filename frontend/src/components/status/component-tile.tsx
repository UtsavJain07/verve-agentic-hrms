"use client";

import { m } from "motion/react";

import { lockInVariants } from "@/components/motion/presets";
import { useReducedMotion } from "@/components/motion/reduced-motion";
import { Tile } from "@/components/verve/tile";
import { formatClockTime, formatLatency } from "@/lib/system/format";
import { CHECK_STATUS_LABELS } from "@/lib/system/status";
import type { ComponentStatus } from "@/lib/system/types";
import { cn } from "@/lib/utils";

import { CHECK_STATUS_DISPLAY, COMPONENT_DISPLAY, isSettled } from "./status-display";
import styles from "./status.module.css";

interface ComponentTileProps {
  component: ComponentStatus;
  /** Position in the grid, for the entrance stagger. */
  index: number;
  className?: string;
}

interface Fact {
  label: string;
  value: string;
  /** Measurements and identifiers read best in the monospaced face. */
  mono: boolean;
}

/** The label/value pairs at the foot of a tile: why it is not healthy, how long it took, which schema revision, which workers. */
function factsFor(component: ComponentStatus): Fact[] {
  const facts: Fact[] = [];
  if (component.detail) {
    facts.push({ label: "Reason", value: component.detail, mono: false });
  }
  if (component.latencyMs !== null) {
    // The API tile shows the browser's own round trip; the others, how long the check took inside the API.
    const label = component.id === "api" ? "Round trip" : "Latency";
    facts.push({ label, value: formatLatency(component.latencyMs), mono: true });
  }
  if (component.revision) {
    facts.push({ label: "Current", value: component.revision.current ?? "none", mono: true });
    facts.push({ label: "Head", value: component.revision.head, mono: true });
  }
  if (component.workers) {
    facts.push({ label: "Workers", value: String(component.workers.count), mono: true });
    const { lastHeartbeatAt } = component.workers;
    facts.push({ label: "Last heartbeat", value: lastHeartbeatAt ? formatClockTime(lastHeartbeatAt) : "never", mono: true });
  }
  return facts;
}

/**
 * One part of the system on the status page. A healthy tile locks flush into
 * the grid with a brief jade flash; a failing one is left sitting askew. The
 * state is always written out next to its icon, never shown by colour alone.
 */
export function ComponentTile({ component, index, className }: ComponentTileProps) {
  const reducedMotion = useReducedMotion();
  const display = CHECK_STATUS_DISPLAY[component.status];
  const { icon: ComponentIcon, role } = COMPONENT_DISPLAY[component.id];
  const StatusIcon = display.icon;
  const facts = factsFor(component);

  return (
    <m.li
      data-testid={`check-${component.id}`}
      data-status={component.status}
      className={cn("relative", className)}
      variants={lockInVariants(reducedMotion)}
      initial="hidden"
      animate={isSettled(component.status) ? "locked" : "loose"}
      custom={index}
    >
      <Tile accent={display.accent} className="h-full">
        <div className="flex items-start justify-between gap-4">
          <span className="grid size-10 place-items-center rounded-tile border border-grout bg-surface-2 text-fg">
            <ComponentIcon aria-hidden className="size-5" strokeWidth={1.75} />
          </span>
          <p className="flex items-center gap-1.5 text-md font-medium text-fg">
            <StatusIcon aria-hidden className={cn("size-4", display.iconClass)} strokeWidth={2} />
            {CHECK_STATUS_LABELS[component.status]}
          </p>
        </div>
        <h3 className="mt-5 text-lg text-fg">{component.name}</h3>
        <p className="mt-1 text-md text-fg-muted">{role}</p>
        {facts.length > 0 && (
          <div className="mt-auto pt-5">
            <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1.5 border-t border-grout pt-4 text-sm">
              {facts.map(({ label, value, mono }) => (
                <div key={label} className="contents">
                  <dt className="text-fg-muted">{label}</dt>
                  <dd className={cn("text-right text-fg wrap-anywhere", mono && "font-mono")}>{value}</dd>
                </div>
              ))}
            </dl>
          </div>
        )}
      </Tile>
      {component.status === "ok" && (
        // Mounts when the check turns healthy, so the flash plays once per recovery.
        <span
          aria-hidden
          className={cn(styles.lockFlash, "pointer-events-none absolute inset-0 rounded-card ring-2 ring-jade/70")}
        />
      )}
    </m.li>
  );
}
