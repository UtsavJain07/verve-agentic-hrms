import Link from "next/link";
import { ArrowRight, Cable, Clock3, Info, TriangleAlert } from "lucide-react";

import { minutesLeftText } from "@/lib/approvals/format";
import { askedFrom, type McpActionView } from "@/lib/approvals/subjects";
import { useMinuteClock } from "@/lib/browser/use-minute-clock";

import { RiskChip } from "./agent-action-brief";

/**
 * What a change asked for by an editor's agent would do, from its preview:
 * each value it changes (before and after), the warnings and notes Verve
 * found, how risky it is, which client and token asked, and how long it
 * waits. Its client could not show a confirmation form, so it is decided
 * here; approving carries it out at once, as you.
 */
export function McpActionBrief({ subject }: { subject: McpActionView }) {
  const left = minutesLeftText(subject.expiresAt, useMinuteClock());
  return (
    <section aria-labelledby="mcp-brief-heading" className="flex flex-col gap-4 rounded-tile border border-terracotta/30 bg-surface-2/60 p-4" data-testid="mcp-action-brief">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h3 id="mcp-brief-heading" className="text-base font-medium text-fg">
          {subject.title}
        </h3>
        <RiskChip risk={subject.risk} />
      </div>

      {subject.rows.length > 0 && (
        <dl className="grid gap-x-6 gap-y-2.5 sm:grid-cols-2" data-testid="preview-rows">
          {subject.rows.map((row) => (
            <div key={row.label} className="flex min-w-0 flex-col gap-0.5">
              <dt className="text-sm text-fg-muted">{row.label}</dt>
              <dd className="flex flex-wrap items-center gap-1.5 text-md break-words text-fg tabular-nums">
                {row.before !== null && (
                  <>
                    <span className="text-fg-muted">{row.before}</span>
                    <ArrowRight aria-hidden className="size-3.5 text-fg-muted" />
                    <span className="sr-only">becomes</span>
                  </>
                )}
                <span>{row.after}</span>
              </dd>
            </div>
          ))}
        </dl>
      )}

      {subject.flags.length > 0 && (
        <ul aria-label="Warnings" className="flex flex-col gap-1.5">
          {subject.flags.map((flag) => (
            <li key={flag} className="flex items-start gap-2 text-sm text-fg">
              <TriangleAlert aria-hidden className="mt-0.5 size-3.5 shrink-0 text-marigold" />
              {flag}
            </li>
          ))}
        </ul>
      )}
      {subject.notes.length > 0 && (
        <ul aria-label="Notes" className="flex flex-col gap-1.5">
          {subject.notes.map((note) => (
            <li key={note} className="flex items-start gap-2 text-sm text-fg-muted">
              <Info aria-hidden className="mt-0.5 size-3.5 shrink-0" />
              {note}
            </li>
          ))}
        </ul>
      )}

      <div className="flex flex-col gap-2 border-t border-grout pt-3 text-sm text-fg-muted">
        <p className="flex items-start gap-2" data-testid="mcp-asked-from">
          <Cable aria-hidden className="mt-0.5 size-4 shrink-0" />
          <span>
            {askedFrom(subject)}, with <code className="font-mono text-fg">{subject.tool}</code>.
          </span>
        </p>
        <p className="flex items-start gap-2" data-testid="mcp-time-left">
          <Clock3 aria-hidden className="mt-0.5 size-4 shrink-0" />
          <span>{left.overdue ? "It has expired, so nothing will be done." : `${left.text}. Nothing is done until you decide; approving carries it out at once, as you.`}</span>
        </p>
        <Link
          href="/app/settings/ai-connections"
          className="-my-1 w-fit rounded-tile py-1 font-medium text-fg underline-offset-4 hover:text-terracotta hover:underline"
        >
          Manage your AI connections
        </Link>
      </div>
    </section>
  );
}
