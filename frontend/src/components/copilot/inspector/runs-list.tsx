"use client";

import Link from "next/link";
import { useInfiniteQuery } from "@tanstack/react-query";
import { FlaskConical, LoaderCircle, MessageSquareText, SearchX, UserRound, X } from "lucide-react";

import { TableSkeleton } from "@/components/admin/table-skeleton";
import { ProblemView } from "@/components/feedback/problem-view";
import { useViewer } from "@/components/session/viewer-provider";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/select-field";
import { MosaicIllustration } from "@/components/verve/mosaic-illustration";
import type { CopilotRunSummary } from "@/lib/api/types";
import { formatEventTime } from "@/lib/audit/format";
import { OUTCOME_LABELS, ROUTE_LABELS, RUN_STATUS_LABELS, formatDuration, runsHeading, tokenCount } from "@/lib/copilot/inspector";
import { toDisplayProblem } from "@/lib/problem";
import { cn } from "@/lib/utils";

import { runsOptions } from "./queries";
import { OutcomeBadge, RunStatusBadge } from "./run-badges";
import { NO_RUNS_FILTERS, RUN_OUTCOMES, RUN_STATUSES, hasRunsFilters, toRunsQuery, useRunsFilters, type RunsFilters } from "./runs-filters";

const HEAD = "h-11 border-b border-grout-strong px-3 text-left text-sm font-medium whitespace-nowrap text-fg-muted";
const CELL = "border-b border-grout px-3 py-3 align-middle";

/**
 * Vera's runs, newest first: each request, how it went and what it spent,
 * opening into the Run Inspector. Everyone sees their own; admins see
 * everyone's and can narrow the list to one person.
 */
export function RunsList() {
  const viewer = useViewer();
  const isAdmin = viewer.role === "admin";
  const [filters, setFilters] = useRunsFilters();
  const query = useInfiniteQuery(runsOptions(toRunsQuery(filters, isAdmin)));
  const runs = query.data?.pages.flatMap((page) => page.items) ?? [];
  const filtered = hasRunsFilters(filters);
  const personName = isAdmin && filters.person ? (runs.find((run) => run.user_id === filters.person)?.user_name ?? "One person") : null;

  function update(change: Partial<RunsFilters>) {
    void setFilters(change);
  }

  let results;
  if (query.isPending) {
    results = <TableSkeleton label="Loading runs" rows={6} />;
  } else if (query.isError && runs.length === 0) {
    results = <ProblemView problem={toDisplayProblem(query.error)} headingLevel="h2" actions={<Button onClick={() => void query.refetch()}>Try again</Button>} />;
  } else if (runs.length === 0) {
    results = <NoRuns filtered={filtered} onClear={() => update(NO_RUNS_FILTERS)} />;
  } else {
    results = (
      // While new filters load, the previous runs stay, dimmed, instead of jumping to a skeleton.
      <div className={cn("transition-opacity duration-ui", query.isPlaceholderData && "opacity-50")}>
        <RunsTable runs={runs} showPerson={isAdmin} onPerson={(person) => update({ person })} caption={runsHeading(personName, isAdmin)} />
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-5" data-testid="runs-list">
      <div className="flex flex-wrap items-end gap-3">
        <SelectField
          label="Status"
          value={filters.status ?? ""}
          onChange={(event) => update({ status: (event.target.value || null) as RunsFilters["status"] })}
          className="w-[calc(50%-0.375rem)] sm:w-52"
        >
          <option value="">Any status</option>
          {RUN_STATUSES.map((status) => (
            <option key={status} value={status}>
              {RUN_STATUS_LABELS[status]}
            </option>
          ))}
        </SelectField>
        <SelectField
          label="Outcome"
          value={filters.outcome ?? ""}
          onChange={(event) => update({ outcome: (event.target.value || null) as RunsFilters["outcome"] })}
          className="w-[calc(50%-0.375rem)] sm:w-52"
        >
          <option value="">Any outcome</option>
          {RUN_OUTCOMES.map((outcome) => (
            <option key={outcome} value={outcome}>
              {OUTCOME_LABELS[outcome]}
            </option>
          ))}
        </SelectField>
        {personName && (
          <span className="flex h-10 items-center gap-2 rounded-tile border border-grout-strong bg-surface-1 pr-1 pl-3 text-md text-fg" data-testid="person-filter">
            <UserRound aria-hidden className="size-4 text-fg-muted" />
            {personName}
            <button
              type="button"
              onClick={() => update({ person: null })}
              aria-label="Show everyone's runs"
              className="grid size-8 cursor-pointer place-items-center rounded-[8px] text-fg-muted hover:bg-surface-3 hover:text-fg"
            >
              <X aria-hidden className="size-4" />
            </button>
          </span>
        )}
        {filtered && (
          <Button variant="ghost" onClick={() => update(NO_RUNS_FILTERS)}>
            <X aria-hidden />
            Clear
          </Button>
        )}
        <p className="ml-auto self-end pb-2 text-md text-fg-muted" aria-live="polite">
          {query.isPlaceholderData
            ? "Updating…"
            : query.isSuccess && `${runs.length} ${runs.length === 1 ? "run" : "runs"} shown${query.hasNextPage ? ", older ones below" : ""}`}
        </p>
      </div>

      {results}

      {query.hasNextPage && (
        <div className="flex justify-center pt-2">
          <Button variant="secondary" onClick={() => void query.fetchNextPage()} disabled={query.isFetchingNextPage}>
            {query.isFetchingNextPage && <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" />}
            {query.isFetchingNextPage ? "Loading older runs…" : "Load older runs"}
          </Button>
        </div>
      )}
      {query.isError && runs.length > 0 && (
        <p role="alert" className="text-md text-fg">
          The next page did not load.{" "}
          <Button variant="link" onClick={() => void query.fetchNextPage()}>
            Try again
          </Button>
        </p>
      )}
    </div>
  );
}

function NoRuns({ filtered, onClear }: { filtered: boolean; onClear: () => void }) {
  return (
    <div className="flex flex-col items-start gap-5 py-10" data-testid="runs-empty">
      <MosaicIllustration variant="missing" />
      <div className="flex flex-col gap-2">
        <h2 className="text-xl text-fg">{filtered ? "No runs match" : "No runs yet"}</h2>
        <p className="max-w-prose text-md text-fg-muted">
          {filtered
            ? "No run has these filters. Clear them to see every run."
            : "Each request to Vera is a run. Ask something, and its steps, checks and costs appear here."}
        </p>
      </div>
      {filtered ? (
        <Button variant="secondary" onClick={onClear}>
          <SearchX aria-hidden />
          Clear filters
        </Button>
      ) : (
        <Button asChild variant="secondary">
          <Link href="/app/vera">
            <MessageSquareText aria-hidden />
            Ask Vera
          </Link>
        </Button>
      )}
    </div>
  );
}

interface RunsTableProps {
  runs: CopilotRunSummary[];
  showPerson: boolean;
  onPerson: (userId: string) => void;
  caption: string;
}

/** The runs as a table; narrow screens scroll it sideways rather than hiding columns. */
function RunsTable({ runs, showPerson, onPerson, caption }: RunsTableProps) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[64rem] border-separate border-spacing-0 text-md">
        <caption className="sr-only">{caption}, newest first</caption>
        <thead>
          <tr>
            <th scope="col" className={HEAD}>
              Request
            </th>
            {showPerson && (
              <th scope="col" className={HEAD}>
                Person
              </th>
            )}
            <th scope="col" className={HEAD}>
              Status
            </th>
            <th scope="col" className={HEAD}>
              Outcome
            </th>
            <th scope="col" className={HEAD}>
              Route
            </th>
            <th scope="col" className={cn(HEAD, "text-right")}>
              Calls
            </th>
            <th scope="col" className={cn(HEAD, "text-right")}>
              Tokens
            </th>
            <th scope="col" className={cn(HEAD, "text-right")}>
              Active time
            </th>
            <th scope="col" className={HEAD}>
              Started
            </th>
          </tr>
        </thead>
        <tbody>
          {runs.map((run) => (
            <RunRow key={run.id} run={run} showPerson={showPerson} onPerson={onPerson} />
          ))}
        </tbody>
      </table>
    </div>
  );
}

function RunRow({ run, showPerson, onPerson }: { run: CopilotRunSummary; showPerson: boolean; onPerson: (userId: string) => void }) {
  const started = run.started_at ?? run.queued_at;
  return (
    <tr className="transition-colors duration-hover hover:bg-surface-2" data-testid="run-row" data-run-id={run.id}>
      <td className={cn(CELL, "max-w-[22rem]")}>
        <span className="flex items-center gap-2">
          <Link
            href={`/app/vera/runs/${run.id}`}
            className="min-w-0 truncate py-1 text-fg underline decoration-terracotta/40 underline-offset-4 hover:decoration-terracotta"
            title={run.message}
          >
            {run.message}
          </Link>
          {run.sandbox_of && (
            <Badge tone="ai">
              <FlaskConical aria-hidden />
              Replay
            </Badge>
          )}
        </span>
      </td>
      {showPerson && (
        <td className={CELL}>
          <button
            type="button"
            onClick={() => onPerson(run.user_id)}
            className="cursor-pointer py-1 text-left whitespace-nowrap text-fg underline decoration-grout-strong underline-offset-4 hover:decoration-fg"
          >
            {run.user_name}
            <span className="sr-only">: show only their runs</span>
          </button>
        </td>
      )}
      <td className={CELL}>
        <RunStatusBadge status={run.status} />
      </td>
      <td className={CELL}>{run.outcome ? <OutcomeBadge outcome={run.outcome} /> : <span className="text-fg-muted">Not yet</span>}</td>
      <td className={cn(CELL, "whitespace-nowrap")}>{run.route ? ROUTE_LABELS[run.route] : <span className="text-fg-muted">Not routed</span>}</td>
      <td className={cn(CELL, "text-right tabular-nums")}>{run.usage.calls}</td>
      <td className={cn(CELL, "text-right tabular-nums")}>{tokenCount(run.usage)}</td>
      <td className={cn(CELL, "text-right whitespace-nowrap tabular-nums")}>{formatDuration(run.usage.active_ms)}</td>
      <td className={cn(CELL, "whitespace-nowrap")}>
        <time dateTime={started}>{formatEventTime(started)}</time>
      </td>
    </tr>
  );
}
