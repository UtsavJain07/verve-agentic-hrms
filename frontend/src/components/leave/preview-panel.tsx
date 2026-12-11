"use client";

import { CircleAlert, LoaderCircle, TriangleAlert } from "lucide-react";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { Skeleton } from "@/components/ui/skeleton";
import type { LeavePreview } from "@/lib/api/types";
import { formatDayShort } from "@/lib/time/calendar";
import { PREVIEW_FLAG_TEXT, formatDayCount, formatDays, splitFlags } from "@/lib/time/leave";

interface PreviewPanelProps {
  preview: LeavePreview | undefined;
  /** A newer preview is on its way. */
  updating: boolean;
  error: unknown;
  /** No dates picked yet. */
  empty: boolean;
  holidayNames: ReadonlyMap<string, string>;
}

/** "Fri 11 Dec, Mon 14 Dec": a few dates, then how many more. */
function listDates(dates: readonly string[], limit = 4): string {
  const shown = dates.slice(0, limit).map(formatDayShort).join(", ");
  return dates.length > limit ? `${shown} and ${dates.length - limit} more` : shown;
}

/**
 * What the picked dates would cost, as the API works it out: working days,
 * the holidays and weekends left out, the balance before and after, who else
 * is out, and anything that stops the request or needs attention.
 */
export function PreviewPanel({ preview, updating, error, empty, holidayNames }: PreviewPanelProps) {
  if (empty) {
    return <p className="rounded-tile border border-dashed border-grout-strong px-4 py-5 text-md text-fg-muted">Pick your dates to see what they cost.</p>;
  }
  if (error) {
    return <InlineProblem error={error} />;
  }
  if (preview === undefined) {
    return <Skeleton className="h-40" />;
  }
  const { blocking, warnings } = splitFlags(preview.flags);
  const summary = `${formatDays(preview.days)}. ${formatDays(preview.balance_after)} left afterwards.`;

  return (
    <section aria-labelledby="preview-heading" aria-busy={updating} className="flex flex-col gap-4 rounded-tile border border-grout-strong bg-surface-1 p-4" data-testid="leave-preview">
      <div className="flex items-center justify-between gap-3">
        <h3 id="preview-heading" className="text-base font-medium text-fg">
          This request
        </h3>
        {updating && <LoaderCircle aria-hidden className="size-4 animate-spin text-fg-muted motion-reduce:animate-none" />}
      </div>
      {/* One short sentence is read out as the dates change; the details are there to explore. */}
      <p aria-live="polite" className="sr-only">
        {summary}
      </p>
      <div className="grid grid-cols-3 gap-3">
        <Figure label="Days" value={formatDayCount(preview.days)} testId="preview-days" />
        <Figure label="Balance now" value={formatDayCount(preview.balance_before)} />
        <Figure label="Left after" value={formatDayCount(preview.balance_after)} />
      </div>
      <dl className="flex flex-col gap-1.5 text-sm">
        {preview.working_dates.length > 0 && <Row label="Working days" value={listDates(preview.working_dates)} />}
        {preview.half_dates.length > 0 && <Row label="Half days" value={listDates(preview.half_dates)} />}
        {preview.holidays_skipped.length > 0 && (
          <Row label="Holidays left out" value={preview.holidays_skipped.map((date) => holidayNames.get(date) ?? formatDayShort(date)).join(", ")} />
        )}
        {preview.weekends_skipped.length > 0 && <Row label="Weekend days left out" value={String(preview.weekends_skipped.length)} />}
        {Number(preview.pending_days) > 0 && <Row label="Already waiting" value={formatDays(preview.pending_days)} />}
        {preview.team_out.length > 0 && (
          <Row label="Also out" value={preview.team_out.map((absence) => `${absence.employee.name} (${absence.status === "pending" ? "asked" : "approved"})`).join(", ")} />
        )}
      </dl>
      {blocking.length > 0 && (
        <ul className="flex flex-col gap-1.5" data-testid="preview-blocking">
          {blocking.map((flag) => (
            <li key={flag} className="flex items-start gap-2 text-sm text-fg">
              <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-vermilion" />
              {PREVIEW_FLAG_TEXT[flag]}
            </li>
          ))}
        </ul>
      )}
      {warnings.length > 0 && (
        <ul className="flex flex-col gap-1.5">
          {warnings.map((flag) => (
            <li key={flag} className="flex items-start gap-2 text-sm text-fg">
              <TriangleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-marigold" />
              {PREVIEW_FLAG_TEXT[flag]}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function Figure({ label, value, testId }: { label: string; value: string; testId?: string }) {
  return (
    <div className="flex flex-col gap-0.5 rounded-tile bg-surface-2 px-3 py-2">
      <span className="text-xs text-fg-muted">{label}</span>
      <span className="font-sans text-xl font-semibold text-fg tabular-nums" data-testid={testId}>
        {value}
      </span>
    </div>
  );
}

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="grid grid-cols-[9rem_minmax(0,1fr)] gap-3">
      <dt className="text-fg-muted">{label}</dt>
      <dd className="text-fg">{value}</dd>
    </div>
  );
}
