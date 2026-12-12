"use client";

import Link from "next/link";
import { ArrowUpRight, Check, MessageSquareText } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { RULE_EXPLANATIONS, RULE_TITLES, detailFacts, fixHref } from "@/lib/payroll/anomalies";
import type { AnomalyView } from "@/lib/payroll/views";
import { firstNameOf } from "@/lib/people/names";
import { cn } from "@/lib/utils";

import { NoteForm } from "./note-form";
import { SeverityChip } from "./severity-chip";

interface AnomalyRowProps {
  anomaly: AnomalyView;
  /** Accept is offered only while the run can take it. */
  canAccept: boolean;
  /** The note form is open on this row. */
  noting: boolean;
  onNote: () => void;
  onCancelNote: () => void;
  onAccept: (note: string) => void;
  pending: boolean;
}

/**
 * One anomaly: how serious it is, what it means for whom, the numbers behind
 * it, and what can be done: accept it with a note, or fix the record in the
 * person's profile and recompute.
 */
export function AnomalyRow({ anomaly, canAccept, noting, onNote, onCancelNote, onAccept, pending }: AnomalyRowProps) {
  const facts = detailFacts(anomaly.details, anomaly.rule);
  const title = RULE_TITLES[anomaly.rule];
  const firstName = firstNameOf(anomaly.employee.name);
  const open = anomaly.status === "open";

  return (
    <li
      data-testid="anomaly"
      data-rule={anomaly.rule}
      data-status={anomaly.status}
      className={cn("flex flex-col gap-3 rounded-tile border px-4 py-3", open ? "border-grout-strong bg-surface-1" : "border-grout bg-surface-1/60")}
    >
      <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
        <div className="flex min-w-0 flex-col gap-1">
          <p className="flex flex-wrap items-center gap-2">
            <SeverityChip severity={anomaly.severity} />
            <span className="text-md font-medium text-fg">{title}</span>
          </p>
          <p className="text-sm text-fg-muted">
            <span className="text-fg">{anomaly.employee.name}</span> <span className="font-mono">{anomaly.employee.code}</span>
          </p>
        </div>
        {open && (
          <div className="flex flex-wrap gap-2">
            <Button asChild variant="ghost" size="sm">
              <Link href={fixHref(anomaly)} aria-label={`Fix ${firstName}'s record`}>
                <ArrowUpRight aria-hidden />
                Fix
              </Link>
            </Button>
            {canAccept && !noting && (
              <Button type="button" variant="secondary" size="sm" onClick={onNote} aria-label={`Accept ${title.toLowerCase()} for ${anomaly.employee.name}`}>
                <Check aria-hidden />
                Accept
              </Button>
            )}
          </div>
        )}
        {anomaly.status === "accepted" && (
          <Badge tone="success">
            <Check aria-hidden />
            Accepted
          </Badge>
        )}
      </div>

      <p className="text-md text-fg-muted">{RULE_EXPLANATIONS[anomaly.rule]}</p>

      {facts.length > 0 && (
        <dl className="grid gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
          {facts.map((fact) => (
            <div key={fact.label} className="flex justify-between gap-3 border-b border-grout py-1">
              <dt className="text-fg-muted">{fact.label}</dt>
              <dd className="text-right text-fg tabular-nums">{fact.value}</dd>
            </div>
          ))}
        </dl>
      )}

      {anomaly.status === "accepted" && anomaly.note && (
        <p className="flex items-start gap-2 border-l-2 border-jade/60 pl-3 text-sm text-fg">
          <MessageSquareText aria-hidden className="mt-0.5 size-3.5 shrink-0 text-fg-muted" />
          <span>
            “{anomaly.note}”{anomaly.decidedBy && <span className="text-fg-muted"> · {anomaly.decidedBy}</span>}
          </span>
        </p>
      )}

      {open && noting && (
        <NoteForm
          label={`Why this is fine for ${firstName}`}
          submitLabel="Accept with this note"
          pending={pending}
          onSubmit={onAccept}
          onCancel={onCancelNote}
        />
      )}
    </li>
  );
}
