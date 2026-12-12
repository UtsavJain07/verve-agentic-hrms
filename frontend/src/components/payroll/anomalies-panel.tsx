"use client";

import { useState } from "react";
import { ChevronRight, CircleAlert, CircleCheck, ListChecks } from "lucide-react";

import { Button } from "@/components/ui/button";
import { SegmentedChoice } from "@/components/ui/segmented-choice";
import {
  RULE_TITLES,
  countBySeverity,
  filterAnomalies,
  severitySummary,
  sortAnomalies,
  type SeverityFilter,
  type StatusFilter,
} from "@/lib/payroll/anomalies";
import type { AnomalyView } from "@/lib/payroll/views";

import { AnomalyRow } from "./anomaly-row";
import { NoteForm } from "./note-form";
import { SeverityChip } from "./severity-chip";

/** What the panel is accepting right now: one anomaly (its id), or all the open ones left. */
export type AcceptPending = { kind: "one"; id: string } | { kind: "rest" } | null;

interface AnomaliesPanelProps {
  anomalies: readonly AnomalyView[];
  /** Why accepting is not possible now (the run is not computed), or null when it is. */
  acceptBlocked: string | null;
  onAccept: (anomaly: AnomalyView, note: string) => void;
  /** Accepts every open anomaly left with one note. */
  onAcceptRest: (anomalies: readonly AnomalyView[], note: string) => void;
  pending: AcceptPending;
  /** Why the last accept did not go through, in plain words. */
  failure: string | null;
}

/**
 * The checks the run raised: open ones first and the most serious on top,
 * with filters by status and severity. Each can be accepted with a note or
 * fixed at the source; "Accept the rest" takes every open one left with one
 * note. Anomalies a recompute no longer raises are fixed, and folded away.
 */
export function AnomaliesPanel({ anomalies, acceptBlocked, onAccept, onAcceptRest, pending, failure }: AnomaliesPanelProps) {
  const [status, setStatus] = useState<StatusFilter>("open");
  const [severity, setSeverity] = useState<SeverityFilter>("all");
  const [noting, setNoting] = useState<string | null>(null);
  const [acceptingRest, setAcceptingRest] = useState(false);

  const open = anomalies.filter((anomaly) => anomaly.status === "open");
  const accepted = anomalies.filter((anomaly) => anomaly.status === "accepted");
  const fixed = sortAnomalies(anomalies.filter((anomaly) => anomaly.status === "fixed"));
  const shown = filterAnomalies(anomalies, status, severity);
  const openCounts = countBySeverity(open);
  const canAccept = acceptBlocked === null;

  return (
    <section aria-labelledby="anomalies-heading" className="flex flex-col gap-4" data-testid="anomalies-panel">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="flex flex-col gap-1">
          <h2 id="anomalies-heading" className="text-xl text-fg">
            Anomalies
          </h2>
          <p className="text-md text-fg-muted" data-testid="anomaly-summary">
            {open.length === 0 ? "Nothing open." : `${open.length} open: ${severitySummary(openCounts)}.`}
            {accepted.length > 0 && ` ${accepted.length} accepted.`}
          </p>
        </div>
        {canAccept && open.length > 0 && !acceptingRest && (
          <Button type="button" variant="secondary" onClick={() => setAcceptingRest(true)}>
            <ListChecks aria-hidden />
            Accept the rest
          </Button>
        )}
      </div>

      {open.length > 0 && (
        <ul aria-label="Open anomalies by severity" className="flex flex-wrap gap-2">
          {(["high", "medium", "low"] as const)
            .filter((level) => openCounts[level] > 0)
            .map((level) => (
              <li key={level}>
                <SeverityChip severity={level} count={openCounts[level]} />
              </li>
            ))}
        </ul>
      )}

      {acceptBlocked && open.length > 0 && <p className="text-sm text-fg-muted">{acceptBlocked}</p>}

      {failure && (
        <p role="alert" className="flex items-start gap-2.5 rounded-tile border border-vermilion/45 bg-vermilion/10 px-3 py-2.5 text-md text-fg">
          <CircleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-vermilion" />
          {failure}
        </p>
      )}

      {acceptingRest && canAccept && open.length > 0 && (
        <NoteForm
          label={`One note for all ${open.length} open (${severitySummary(openCounts)}): why they are fine`}
          submitLabel={`Accept ${open.length} with this note`}
          pending={pending?.kind === "rest"}
          onSubmit={(note) => onAcceptRest(open, note)}
          onCancel={() => setAcceptingRest(false)}
        />
      )}

      {anomalies.length === 0 ? (
        <p className="flex items-center gap-2.5 rounded-tile border border-dashed border-grout-strong px-4 py-6 text-md text-fg-muted">
          <CircleCheck aria-hidden className="size-4 text-jade" />
          No anomalies. Every payslip passed the checks.
        </p>
      ) : (
        <>
          <div className="flex flex-wrap gap-4">
            <SegmentedChoice
              legend="Show"
              choices={[
                { value: "open", label: `Open (${open.length})` },
                { value: "accepted", label: `Accepted (${accepted.length})` },
                { value: "all", label: "All" },
              ]}
              value={status}
              onChange={setStatus}
              className="w-full max-w-sm"
            />
            <SegmentedChoice
              legend="Severity"
              choices={[
                { value: "all", label: "All" },
                { value: "high", label: "High" },
                { value: "medium", label: "Medium" },
                { value: "low", label: "Low" },
              ]}
              value={severity}
              onChange={setSeverity}
              className="w-full max-w-sm"
            />
          </div>

          {shown.length === 0 ? (
            <p className="text-md text-fg-muted">None match these filters.</p>
          ) : (
            <ul aria-label="Anomalies" className="flex flex-col gap-2">
              {shown.map((anomaly) => (
                <AnomalyRow
                  key={anomaly.id}
                  anomaly={anomaly}
                  canAccept={canAccept}
                  noting={noting === anomaly.id}
                  onNote={() => setNoting(anomaly.id)}
                  onCancelNote={() => setNoting(null)}
                  onAccept={(note) => onAccept(anomaly, note)}
                  pending={pending?.kind === "one" && pending.id === anomaly.id}
                />
              ))}
            </ul>
          )}
        </>
      )}

      {fixed.length > 0 && (
        <details className="group rounded-tile border border-grout px-4 py-2" data-testid="fixed-anomalies">
          <summary className="flex cursor-pointer list-none items-center gap-2 py-1 text-md text-fg-muted marker:hidden">
            <ChevronRight aria-hidden className="size-4 transition-transform duration-ui group-open:rotate-90 motion-reduce:transition-none" />
            {fixed.length} fixed by a recompute
          </summary>
          <ul className="mt-2 flex flex-col divide-y divide-grout">
            {fixed.map((anomaly) => (
              <li key={anomaly.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2 text-sm">
                <span className="text-fg">{RULE_TITLES[anomaly.rule]}</span>
                <span className="text-fg-muted">
                  {anomaly.employee.name} <span className="font-mono">{anomaly.employee.code}</span>
                </span>
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}
