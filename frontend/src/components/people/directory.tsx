"use client";

import { useRef } from "react";
import { flushSync } from "react-dom";
import dynamic from "next/dynamic";
import { useInfiniteQuery } from "@tanstack/react-query";
import { LoaderCircle, SearchX, UserPlus } from "lucide-react";

import { ProblemView } from "@/components/feedback/problem-view";
import { useViewer } from "@/components/session/viewer-provider";
import { Button } from "@/components/ui/button";
import { MosaicIllustration } from "@/components/verve/mosaic-illustration";
import type { PeopleSort } from "@/lib/api/types";
import { peopleListOptions } from "@/lib/people/queries";
import { toDisplayProblem } from "@/lib/problem";
import { can } from "@/lib/session/viewer";
import { cn } from "@/lib/utils";

import { DirectorySkeleton } from "./directory-skeleton";
import { PeopleGrid } from "./people-grid";
import { PeopleTable } from "./people-table";
import { PeopleToolbar, ViewSwitch } from "./people-toolbar";
import { hasActiveFilters, toPeopleListParams, usePeopleFilters, type PeopleFilters } from "./people-filters";

/* The form's code loads when someone is about to open it (hover or focus on the button), not with the page. */
function loadAddEmployee() {
  return import("./add-employee/add-employee-dialog");
}
const AddEmployeeDialog = dynamic(loadAddEmployee, { ssr: false });

/**
 * Runs `update` inside a view transition where the browser has them, so the
 * avatars glide between their places in the table and in the tiles.
 */
function withViewTransition(update: () => void) {
  if (typeof document.startViewTransition !== "function") {
    update();
    return;
  }
  document.startViewTransition(() => flushSync(update));
}

/** The people directory: filters, the results as a table or tiles, and "Add employee" for HR. */
export function Directory() {
  const viewer = useViewer();
  const [filters, setFilters] = usePeopleFilters();
  const params = toPeopleListParams(filters);
  const query = useInfiniteQuery(peopleListOptions(params));
  const people = query.data?.pages.flatMap((page) => page.items) ?? [];
  const canAdd = can(viewer, "employee.write");
  const addButton = useRef<HTMLButtonElement>(null);

  function update(change: Partial<PeopleFilters>) {
    void setFilters(change);
  }

  function loadMore() {
    if (query.hasNextPage && !query.isFetchingNextPage && !query.isError) {
      void query.fetchNextPage();
    }
  }

  let results;
  if (query.isPending) {
    results = <DirectorySkeleton />;
  } else if (query.isError && people.length === 0) {
    results = (
      <ProblemView
        problem={toDisplayProblem(query.error)}
        headingLevel="h2"
        actions={<Button onClick={() => void query.refetch()}>Try again</Button>}
      />
    );
  } else if (people.length === 0) {
    results = (
      <div className="flex flex-col items-start gap-5 py-10">
        <MosaicIllustration variant="missing" />
        <div className="flex flex-col gap-2">
          <h2 className="text-xl text-fg">No one matches</h2>
          <p className="max-w-prose text-md text-fg-muted">
            Nobody fits these filters. Try a shorter search, or clear the filters to see everyone.
          </p>
        </div>
        {hasActiveFilters(filters) && (
          <Button variant="secondary" onClick={() => update({ q: "", department: null, location: null, status: null })}>
            <SearchX aria-hidden />
            Clear filters
          </Button>
        )}
      </div>
    );
  } else {
    results = (
      // While a new filter loads, the old results stay in place, dimmed, instead of jumping to a skeleton.
      <div className={cn("transition-opacity duration-ui", query.isPlaceholderData && "opacity-50")}>
        {filters.view === "table" ? (
          <PeopleTable people={people} sort={filters.sort} onSort={(sort: PeopleSort) => update({ sort })} onNearEnd={loadMore} />
        ) : (
          <PeopleGrid people={people} />
        )}
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-5">
      <PeopleToolbar filters={filters} onChange={update} />

      <div className="flex flex-wrap items-center gap-3">
        <p className="mr-auto text-md text-fg-muted" aria-live="polite">
          {query.isSuccess &&
            `${people.length} ${people.length === 1 ? "person" : "people"} shown${query.hasNextPage ? ", more below" : ""}`}
        </p>
        <ViewSwitch view={filters.view} onChange={(view) => withViewTransition(() => update({ view }))} />
        {canAdd && (
          <Button
            ref={addButton}
            onPointerEnter={() => void loadAddEmployee()}
            onFocus={() => void loadAddEmployee()}
            onClick={() => update({ add: true })}
          >
            <UserPlus aria-hidden />
            Add employee
          </Button>
        )}
      </div>

      {results}

      {query.hasNextPage && (
        <div className="flex justify-center pt-2">
          <Button variant="secondary" onClick={loadMore} disabled={query.isFetchingNextPage}>
            {query.isFetchingNextPage && <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" />}
            {query.isFetchingNextPage ? "Loading more people…" : "Load more people"}
          </Button>
        </div>
      )}
      {query.isError && people.length > 0 && (
        <p role="alert" className="text-md text-fg">
          The next page did not load. <Button variant="link" onClick={() => void query.fetchNextPage()}>Try again</Button>
        </p>
      )}

      {/* ?add=true opens the form, so the command palette can link straight to it. */}
      {canAdd && filters.add && <AddEmployeeDialog onClose={() => setFilters({ add: false })} returnFocus={addButton} />}
    </div>
  );
}
