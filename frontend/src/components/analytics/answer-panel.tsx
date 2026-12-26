"use client";

import Link from "next/link";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, LoaderCircle, Pin } from "lucide-react";

import { ChartView } from "@/components/charts/chart-view";
import { InlineProblem } from "@/components/feedback/inline-problem";
import { Button } from "@/components/ui/button";
import { Tile } from "@/components/verve/tile";
import { answerNotes, answerSpec, canPin, type AnalyticsAnswer } from "@/lib/analytics/answers";
import { api } from "@/lib/api/client";
import { queryKeys } from "@/lib/api/query-keys";
import { unwrap } from "@/lib/api/request";
import { rowCountText } from "@/lib/charts/format";

import { SqlView } from "./sql-view";

/**
 * Pins the answer to the Command Center. The API keeps one pin per SQL, so
 * pinning an answer already pinned is the same success. Once pinned, the
 * button stays where it was (focus with it) and says so.
 */
function PinButton({ queryId }: { queryId: string }) {
  const queryClient = useQueryClient();
  const pin = useMutation({
    mutationFn: () => unwrap(api.POST("/analytics/pins", { body: { query_id: queryId } })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.analytics.pins() }),
  });
  const pinned = pin.isSuccess;

  return (
    <div className="flex flex-col items-end gap-2">
      <div className="flex flex-wrap items-center justify-end gap-3">
        {pinned && (
          <Link href="/app" className="text-sm text-fg-muted underline-offset-4 transition-colors duration-hover hover:text-fg hover:underline">
            Open the Command Center
          </Link>
        )}
        <Button
          type="button"
          variant={pinned ? "secondary" : "primary"}
          size="sm"
          aria-disabled={pinned || pin.isPending}
          data-testid="pin-answer"
          onClick={() => {
            if (!pinned && !pin.isPending) {
              pin.mutate();
            }
          }}
        >
          {pin.isPending ? (
            <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" />
          ) : pinned ? (
            <Check aria-hidden className="text-jade" />
          ) : (
            <Pin aria-hidden />
          )}
          {pinned ? "Pinned" : "Pin to Command Center"}
        </Button>
      </div>
      <p role="status" className="sr-only">
        {pinned ? "Pinned to the Command Center." : ""}
      </p>
      {pin.isError && <InlineProblem error={pin.error} className="max-w-md" />}
    </div>
  );
}

/**
 * An answer to Ask your data: what it shows in a sentence, the chart (drawn
 * as it arrives), how many rows came back, the pin, and the SQL that ran. Its
 * code, with the charts', loads only once someone asks.
 */
export default function AnswerPanel({ answer }: { answer: AnalyticsAnswer }) {
  const spec = answerSpec(answer);
  const notes = answerNotes(answer);

  return (
    <Tile tilt={false} accent="lapis" data-testid="analytics-answer" data-status={answer.status}>
      <div className="flex flex-col gap-4">
        <p className="text-sm text-fg-muted [overflow-wrap:anywhere]">You asked: “{answer.question}”</p>
        {answer.explanation && <p className="max-w-prose text-md text-fg">{answer.explanation}</p>}
        {spec && (
          <>
            <ChartView id={`answer-${answer.id}`} spec={spec} columns={answer.columns} rows={answer.rows} size="wide" headingLevel={3} rolling />
            <div className="flex flex-wrap items-start justify-between gap-3">
              <p data-testid="answer-row-count" className="pt-1.5 text-sm text-fg-muted">
                {rowCountText(answer.row_count)}
              </p>
              {canPin(answer) && <PinButton queryId={answer.id} />}
            </div>
          </>
        )}
        {notes.length > 0 && (
          <ul className="flex list-disc flex-col gap-1 pl-5 text-sm text-fg-muted">
            {notes.map((note) => (
              <li key={note}>{note}</li>
            ))}
          </ul>
        )}
        {answer.sql && (
          <>
            <SqlView sql={answer.sql} />
            <p className="text-xs text-fg-muted">
              The SQL was written by AI and checked before it ran: it can only read the analytics views, and only as you.
            </p>
          </>
        )}
      </div>
    </Tile>
  );
}
