"use client";

import { useInfiniteQuery } from "@tanstack/react-query";
import { LoaderCircle, SearchX, X } from "lucide-react";

import { ProblemView } from "@/components/feedback/problem-view";
import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/select-field";
import { MosaicIllustration } from "@/components/verve/mosaic-illustration";
import { AUDIT_ACTION_GROUPS, ENTITY_TYPES, entityLabel } from "@/lib/audit/format";
import { auditEventsOptions } from "@/lib/audit/queries";
import { toDisplayProblem } from "@/lib/problem";
import { cn } from "@/lib/utils";

import { TableSkeleton } from "../table-skeleton";
import { AuditTable } from "./audit-table";
import { hasAuditFilters, toAuditQuery, useAuditFilters, type AuditFilters } from "./audit-filters";

const NO_FILTERS: AuditFilters = { type: null, action: null, about: null };

/** The audit log: filters, the events a page at a time, and the way to the next page. */
export function AuditBrowser() {
  const [filters, setFilters] = useAuditFilters();
  const query = useInfiniteQuery(auditEventsOptions(toAuditQuery(filters)));
  const events = query.data?.pages.flatMap((page) => page.items) ?? [];
  const filtered = hasAuditFilters(filters);

  function update(change: Partial<AuditFilters>) {
    void setFilters(change);
  }

  let results;
  if (query.isPending) {
    results = <TableSkeleton label="Loading events" rows={6} />;
  } else if (query.isError && events.length === 0) {
    results = (
      <ProblemView
        problem={toDisplayProblem(query.error)}
        headingLevel="h2"
        actions={<Button onClick={() => void query.refetch()}>Try again</Button>}
      />
    );
  } else if (events.length === 0) {
    results = (
      <div className="flex flex-col items-start gap-5 py-10">
        <MosaicIllustration variant="missing" />
        <div className="flex flex-col gap-2">
          <h2 className="text-xl text-fg">{filtered ? "No events match" : "Nothing recorded yet"}</h2>
          <p className="max-w-prose text-md text-fg-muted">
            {filtered
              ? "Nothing was recorded with these filters. Clear them to see every event."
              : "Changes to people, pay, leave, reviews and sign-ins appear here as they happen."}
          </p>
        </div>
        {filtered && (
          <Button variant="secondary" onClick={() => update(NO_FILTERS)}>
            <SearchX aria-hidden />
            Clear filters
          </Button>
        )}
      </div>
    );
  } else {
    results = (
      // While new filters load, the previous events stay, dimmed, instead of jumping to a skeleton.
      <div className={cn("transition-opacity duration-ui", query.isPlaceholderData && "opacity-50")}>
        <AuditTable events={events} />
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-5">
      <div className="flex flex-wrap items-end gap-3">
        <SelectField
          label="About"
          value={filters.type ?? ""}
          onChange={(event) => update({ type: event.target.value || null })}
          className="w-[calc(50%-0.375rem)] sm:w-48"
        >
          <option value="">Anything</option>
          {ENTITY_TYPES.map((type) => (
            <option key={type} value={type}>
              {entityLabel(type)}
            </option>
          ))}
        </SelectField>
        <SelectField
          label="Action"
          value={filters.action ?? ""}
          onChange={(event) => update({ action: event.target.value || null })}
          className="w-[calc(50%-0.375rem)] sm:w-64"
        >
          <option value="">Any action</option>
          {AUDIT_ACTION_GROUPS.map((group) => (
            <optgroup key={group.label} label={group.label}>
              {group.actions.map((action) => (
                <option key={action} value={action}>
                  {action}
                </option>
              ))}
            </optgroup>
          ))}
        </SelectField>
        {filters.about && (
          <span className="flex h-10 items-center gap-2 rounded-tile border border-grout-strong bg-surface-1 pr-1 pl-3 text-md text-fg">
            One record <code className="font-mono text-xs text-fg-muted">{filters.about.slice(0, 8)}</code>
            <button
              type="button"
              onClick={() => update({ about: null })}
              aria-label="Show events about every record"
              className="grid size-8 cursor-pointer place-items-center rounded-[8px] text-fg-muted hover:bg-surface-3 hover:text-fg"
            >
              <X aria-hidden className="size-4" />
            </button>
          </span>
        )}
        {filtered && (
          <Button variant="ghost" onClick={() => update(NO_FILTERS)}>
            <X aria-hidden />
            Clear
          </Button>
        )}
        <p className="ml-auto self-end pb-2 text-md text-fg-muted" aria-live="polite">
          {query.isPlaceholderData
            ? "Updating…"
            : query.isSuccess &&
              `${events.length} ${events.length === 1 ? "event" : "events"} shown${query.hasNextPage ? ", older ones below" : ""}`}
        </p>
      </div>

      {results}

      {query.hasNextPage && (
        <div className="flex justify-center pt-2">
          <Button variant="secondary" onClick={() => void query.fetchNextPage()} disabled={query.isFetchingNextPage}>
            {query.isFetchingNextPage && <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" />}
            {query.isFetchingNextPage ? "Loading older events…" : "Load older events"}
          </Button>
        </div>
      )}
      {query.isError && events.length > 0 && (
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
