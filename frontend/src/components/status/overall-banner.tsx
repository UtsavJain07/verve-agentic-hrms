"use client";

import { RefreshCw } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Tile } from "@/components/verve/tile";
import { formatClockTime } from "@/lib/system/format";
import { STATUS_POLL_INTERVAL_MS } from "@/lib/system/queries";
import type { OverallState } from "@/lib/system/types";
import { cn } from "@/lib/utils";

import { OVERALL_DISPLAY } from "./status-display";
import styles from "./status.module.css";

interface OverallBannerProps {
  state: OverallState;
  title: string;
  description: string;
  /** When the latest check finished, in epoch milliseconds; 0 before the first one. */
  checkedAt: number;
  /** True while a check is in flight. */
  checking: boolean;
  onCheckNow: () => void;
}

/**
 * The verdict for the whole system. Screen readers hear the headline and its
 * explanation whenever they change (a polite live region); the time of the
 * last check sits outside that region, so the 10-second polls stay silent.
 */
export function OverallBanner({ state, title, description, checkedAt, checking, onCheckNow }: OverallBannerProps) {
  const display = OVERALL_DISPLAY[state];
  const Icon = display.icon;

  return (
    <Tile accent={display.accent} tilt={false} data-testid="overall-status" data-state={state}>
      <div className="flex flex-col gap-5 sm:flex-row sm:items-center">
        <span className="grid size-14 shrink-0 place-items-center rounded-tile border border-grout bg-surface-2 shadow-glaze">
          <Icon aria-hidden className={cn("size-7", display.iconClass)} strokeWidth={1.75} />
        </span>
        <div aria-live="polite" aria-atomic="true" className="flex min-w-0 flex-1 flex-col gap-1">
          <h2 className="text-xl text-fg sm:text-2xl">{title}</h2>
          <p className="text-md text-fg-muted">{description}</p>
        </div>
        <Button variant="secondary" size="sm" className="self-start sm:self-center" onClick={onCheckNow}>
          {/* The label stays put while a check runs, so the button never changes width mid-poll. */}
          <RefreshCw aria-hidden className={cn(checking && "animate-spin motion-reduce:animate-none")} />
          Check now
        </Button>
      </div>

      <div className="mt-6 flex items-center gap-3 text-sm text-fg-muted">
        <p className="shrink-0">
          {checkedAt > 0 ? (
            <>
              Last checked <time dateTime={new Date(checkedAt).toISOString()}>{formatClockTime(checkedAt)}</time>
            </>
          ) : (
            "Waiting for the first check"
          )}
        </p>
        {/* Fills up until the next automatic check; restarts whenever a check lands. */}
        <span aria-hidden className="h-1 min-w-8 flex-1 overflow-hidden rounded-chip bg-surface-3">
          {checkedAt > 0 && (
            <span
              key={checkedAt}
              className={cn(styles.pollProgress, "block h-full rounded-chip bg-fg-muted/50")}
              style={{ "--poll-interval": `${STATUS_POLL_INTERVAL_MS}ms` }}
            />
          )}
        </span>
        <p className="hidden shrink-0 sm:block">Refreshes every {STATUS_POLL_INTERVAL_MS / 1000} s</p>
      </div>
    </Tile>
  );
}
