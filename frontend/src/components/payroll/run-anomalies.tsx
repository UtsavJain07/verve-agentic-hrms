"use client";

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { Skeleton } from "@/components/ui/skeleton";
import { queryKeys } from "@/lib/api/query-keys";
import { RULE_TITLES, acceptSummary } from "@/lib/payroll/anomalies";
import { anomalyOf } from "@/lib/payroll/map";
import { isOutOfDate, payrollFailureText } from "@/lib/payroll/problems";
import { anomaliesOptions } from "@/lib/payroll/queries";
import { acceptBlockedReason } from "@/lib/payroll/status";
import type { AnomalyView, RunView } from "@/lib/payroll/views";

import { AnomaliesPanel, type AcceptPending } from "./anomalies-panel";
import { useAcceptAnomalies, useAcceptAnomaly } from "./use-run-steps";

/**
 * The run's anomalies, wired to the API: accepting one sends its note with
 * the version on screen (If-Match); "accept the rest" sends every open one
 * left with one note, and each is accepted or refused on its own. Only a
 * computed run takes notes; otherwise the panel says why not.
 */
export function RunAnomalies({ run }: { run: RunView }) {
  const queryClient = useQueryClient();
  const anomalies = useQuery(anomaliesOptions(run.id));
  const acceptOne = useAcceptAnomaly(run.id);
  const acceptMany = useAcceptAnomalies(run.id);
  const [failure, setFailure] = useState<string | null>(null);
  const [announcement, setAnnouncement] = useState("");

  if (anomalies.isPending) {
    return (
      <div role="status">
        <span className="sr-only">Loading the anomalies</span>
        <Skeleton className="h-64 rounded-card" />
      </div>
    );
  }
  if (anomalies.isError) {
    return <InlineProblem error={anomalies.error} onRetry={() => void anomalies.refetch()} />;
  }

  function failed(error: unknown) {
    setFailure(payrollFailureText(error));
    if (isOutOfDate(error)) {
      void queryClient.invalidateQueries({ queryKey: queryKeys.payroll.run(run.id) });
    }
  }

  function accept(anomaly: AnomalyView, note: string) {
    setFailure(null);
    acceptOne.mutate(
      { anomaly, note },
      {
        onSuccess: () => setAnnouncement(`Accepted: ${RULE_TITLES[anomaly.rule].toLowerCase()} for ${anomaly.employee.name}.`),
        onError: failed,
      },
    );
  }

  function acceptRest(open: readonly AnomalyView[], note: string) {
    setFailure(null);
    acceptMany.mutate(
      { anomalies: open, note },
      {
        onSuccess: (result) => {
          const summary = acceptSummary(result);
          if (result.failed > 0) {
            setFailure(summary);
          } else {
            setAnnouncement(summary);
          }
        },
        onError: failed,
      },
    );
  }

  let pending: AcceptPending = null;
  if (acceptOne.isPending) {
    pending = { kind: "one", id: acceptOne.variables.anomaly.id };
  } else if (acceptMany.isPending) {
    pending = { kind: "rest" };
  }

  return (
    <div className="glaze rounded-card p-5 sm:p-6">
      <AnomaliesPanel
        anomalies={anomalies.data.map(anomalyOf)}
        acceptBlocked={acceptBlockedReason(run.status)}
        onAccept={accept}
        onAcceptRest={acceptRest}
        pending={pending}
        failure={failure}
      />
      <p aria-live="polite" className="sr-only">
        {announcement}
      </p>
    </div>
  );
}
