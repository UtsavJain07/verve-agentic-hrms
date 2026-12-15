import Link from "next/link";
import { ArrowRight, Info, MessageSquareText, ShieldAlert, ShieldCheck, ShieldX, TriangleAlert } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { RISK_LABELS, RISK_TONES, type AgentActionView, type Risk } from "@/lib/approvals/subjects";

const RISK_ICONS = { low: ShieldCheck, medium: ShieldAlert, high: ShieldX } as const;

/** How much could go wrong, as a chip: jade, amber or vermilion, always with its words. */
export function RiskChip({ risk }: { risk: Risk }) {
  const Icon = RISK_ICONS[risk];
  return (
    <Badge tone={RISK_TONES[risk]} data-testid="risk-chip" data-risk={risk}>
      <Icon aria-hidden />
      {RISK_LABELS[risk]}
    </Badge>
  );
}

/**
 * What one of Vera's proposals would do, from its preview: each value it
 * changes (before and after), the warnings and notes Vera found, how risky it
 * is, and the conversation it came from. The inbox only approves or rejects;
 * changing it first happens in the conversation.
 */
export function AgentActionBrief({ subject }: { subject: AgentActionView }) {
  return (
    <section
      aria-labelledby="agent-brief-heading"
      className="flex flex-col gap-4 rounded-tile border border-lapis/30 bg-surface-2/60 p-4"
      data-testid="agent-action-brief"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h3 id="agent-brief-heading" className="text-base font-medium text-fg">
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

      <div className="flex flex-wrap items-center justify-between gap-3 border-t border-grout pt-3">
        <p className="text-sm text-fg-muted">Approving carries it out now, as you. To change it first, edit it in the conversation.</p>
        <Link
          href={subject.conversationHref}
          className="-my-1 flex items-center gap-1.5 rounded-tile py-1 text-sm font-medium text-fg underline-offset-4 hover:text-terracotta hover:underline"
        >
          <MessageSquareText aria-hidden className="size-4" />
          Open the conversation
        </Link>
      </div>
    </section>
  );
}
