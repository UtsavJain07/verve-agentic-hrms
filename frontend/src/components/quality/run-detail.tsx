import Link from "next/link";
import { ArrowLeft, FlaskConical } from "lucide-react";

import { PageProblem } from "@/components/feedback/page-problem";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import type { EvalRunDetail } from "@/lib/api/types";
import { formatMeasurement, formatRunDate } from "@/lib/quality/format";
import { QUALITY_PAGE, readResultsQuery } from "@/lib/quality/links";
import { FAKE_NOTICE } from "@/lib/quality/mode";
import { SPLIT_LABELS, SUITE_LABELS, itemsText } from "@/lib/quality/suites";
import { load, pageApi } from "@/lib/server/page-api";

import { FailingItems, RESULTS_PAGE_SIZE } from "./failing-items";
import { ModeBadge } from "./mode-badge";
import { RunCategories, RunMetrics } from "./run-metrics";
import { RunProvenance, VerifyReport } from "./run-provenance";

type Params = Promise<{ runId: string }>;
type SearchParams = Promise<Record<string, string | string[] | undefined>>;

/** The run's name, how it was measured, and, for a fake-sourced run, the notice that its numbers measure no model. */
function RunHeader({ run }: { run: EvalRunDetail }) {
  return (
    <header className="flex flex-col gap-4 rounded-card border border-grout bg-surface-1 p-5" data-testid="run-header" data-suite={run.suite} data-run-id={run.run_id}>
      <div className="flex flex-col gap-1">
        <h2 className="text-2xl text-fg">{SUITE_LABELS[run.suite]}</h2>
        <p className="font-mono text-sm text-fg-muted [overflow-wrap:anywhere]">{run.run_id}</p>
      </div>
      <ModeBadge mode={run.mode} fakeSourced={run.fake_sourced} />
      {run.fake_sourced && (
        <p role="note" data-testid="fake-banner" className="flex items-start gap-2 rounded-tile border border-marigold/45 bg-marigold/12 px-3 py-2.5 text-md text-fg">
          <FlaskConical aria-hidden className="mt-1 size-4 shrink-0 text-marigold" />
          {FAKE_NOTICE}.
        </p>
      )}
      <dl className="grid grid-cols-2 gap-x-6 gap-y-3 md:grid-cols-4">
        <div className="flex flex-col gap-0.5">
          <dt className="text-sm text-fg-muted">Headline</dt>
          <dd className="text-md text-fg tabular-nums" data-testid="run-headline">
            {run.headline ? (
              <>
                {formatMeasurement(run.headline)}
                <span className="block text-sm text-fg-muted">{run.headline.label}</span>
              </>
            ) : (
              "–"
            )}
          </dd>
        </div>
        <div className="flex flex-col gap-0.5">
          <dt className="text-sm text-fg-muted">Split</dt>
          <dd className="text-md text-fg">{SPLIT_LABELS[run.split]}</dd>
        </div>
        <div className="flex flex-col gap-0.5">
          <dt className="text-sm text-fg-muted">Size</dt>
          <dd className="text-md text-fg tabular-nums">{itemsText(run.items, run.trials)}</dd>
        </div>
        <div className="flex flex-col gap-0.5">
          <dt className="text-sm text-fg-muted">Finished</dt>
          <dd className="text-md text-fg">
            <time dateTime={run.finished_at}>{formatRunDate(run.finished_at)}</time>
          </dd>
        </div>
      </dl>
      <div className="flex flex-wrap gap-2">
        {run.headline_run && <Badge tone="brand">Headline run</Badge>}
        {!run.complete && <Badge tone="warning">Incomplete: not every item ran</Badge>}
      </div>
    </header>
  );
}

function NoSuchRun() {
  return (
    <div className="flex flex-col items-start gap-4" data-testid="eval-run-missing">
      <h2 className="text-2xl text-fg">There is no such run</h2>
      <p className="max-w-prose text-md text-fg-muted">This link does not lead to a loaded evaluation run. Check that it was copied in full, or pick the run from the Quality page.</p>
      <Button asChild variant="secondary">
        <Link href={QUALITY_PAGE}>
          <ArrowLeft aria-hidden />
          Back to Quality
        </Link>
      </Button>
    </div>
  );
}

/**
 * One evaluation run, read on the server as the viewer: its header and mode,
 * every metric with its interval, the metrics by category, the failing items
 * (a page at a time, filtered by category through the address), its
 * provenance, and the command that verifies it.
 */
export async function RunDetail({ params, searchParams }: { params: Params; searchParams: SearchParams }) {
  const [{ runId }, query, api] = await Promise.all([params, searchParams, pageApi()]);
  const filter = readResultsQuery(query);
  const [run, results] = await Promise.all([
    load(api.GET("/admin/quality/runs/{run_id}", { params: { path: { run_id: runId } } })),
    load(
      api.GET("/admin/quality/runs/{run_id}/results", {
        params: { path: { run_id: runId }, query: { passed: false, category: filter.category, cursor: filter.cursor, limit: RESULTS_PAGE_SIZE } },
      }),
    ),
  ]);
  if (!run.ok) {
    return run.problem.status === 404 || run.problem.status === 422 ? <NoSuchRun /> : <PageProblem problem={run.problem} />;
  }
  const detail = run.data;
  return (
    <div className="flex flex-col gap-12" data-testid="eval-run">
      <RunHeader run={detail} />
      <RunMetrics metrics={detail.metrics} />
      <RunCategories categories={detail.categories} />
      <FailingItems runId={detail.run_id} failures={detail.failures} categories={detail.categories.map((category) => category.category)} query={filter} results={results} />
      <RunProvenance provenance={detail.provenance} />
      <VerifyReport command={detail.provenance.verify_command} />
    </div>
  );
}

/** The run's outline while the server reads it. */
export function RunSkeleton() {
  return (
    <div role="status" className="flex flex-col gap-6">
      <span className="sr-only">Loading the run</span>
      <Skeleton className="h-56 rounded-card" />
      <Skeleton className="h-72 rounded-card" />
      <Skeleton className="h-48 rounded-card" />
    </div>
  );
}
