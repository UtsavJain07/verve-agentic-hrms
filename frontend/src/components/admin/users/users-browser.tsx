"use client";

import { useInfiniteQuery } from "@tanstack/react-query";
import { LoaderCircle, SearchX, X } from "lucide-react";

import { ProblemView } from "@/components/feedback/problem-view";
import { useViewer } from "@/components/session/viewer-provider";
import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/select-field";
import { MosaicIllustration } from "@/components/verve/mosaic-illustration";
import { adminUsersOptions } from "@/lib/admin/queries";
import { useMinuteClock } from "@/lib/browser/use-minute-clock";
import { toDisplayProblem } from "@/lib/problem";
import { ROLE_LABELS } from "@/lib/session/viewer";
import { cn } from "@/lib/utils";

import { TableSkeleton } from "../table-skeleton";
import { UserRow } from "./user-row";
import { UserSearch } from "./user-search";
import { ROLES, toUsersQuery, useUsersFilters, type UsersFilters } from "./users-filters";

const HEAD = "h-11 border-b border-grout-strong px-3 text-left text-sm font-medium whitespace-nowrap text-fg-muted";

/** Users and roles: search, a role filter, and one row per user with their controls. */
export function UsersBrowser() {
  const viewer = useViewer();
  const now = useMinuteClock();
  const [filters, setFilters] = useUsersFilters();
  const params = toUsersQuery(filters);
  const query = useInfiniteQuery(adminUsersOptions(params));
  const users = query.data?.pages.flatMap((page) => page.items) ?? [];
  const filtered = params.q !== undefined || params.role !== undefined;

  function update(change: Partial<UsersFilters>) {
    void setFilters(change);
  }

  let results;
  if (query.isPending) {
    results = <TableSkeleton label="Loading users" rows={6} />;
  } else if (query.isError && users.length === 0) {
    results = (
      <ProblemView
        problem={toDisplayProblem(query.error)}
        headingLevel="h2"
        actions={<Button onClick={() => void query.refetch()}>Try again</Button>}
      />
    );
  } else if (users.length === 0) {
    results = (
      <div className="flex flex-col items-start gap-5 py-10">
        <MosaicIllustration variant="missing" />
        <div className="flex flex-col gap-2">
          <h2 className="text-xl text-fg">No users match</h2>
          <p className="max-w-prose text-md text-fg-muted">Try a shorter search, or clear the filters to see everyone.</p>
        </div>
        {filtered && (
          <Button variant="secondary" onClick={() => update({ q: "", role: null })}>
            <SearchX aria-hidden />
            Clear filters
          </Button>
        )}
      </div>
    );
  } else {
    results = (
      <div className={cn("overflow-x-auto transition-opacity duration-ui", query.isPlaceholderData && "opacity-50")}>
        <table className="w-full min-w-[52rem] table-fixed border-separate border-spacing-0 text-md">
          <caption className="sr-only">Users, ordered by email</caption>
          <thead>
            <tr>
              <th scope="col" className={HEAD}>
                Person
              </th>
              <th scope="col" className={cn(HEAD, "w-44")}>
                Role
              </th>
              <th scope="col" className={cn(HEAD, "w-40")}>
                Sign-in
              </th>
              <th scope="col" className={cn(HEAD, "w-36")}>
                Last signed in
              </th>
              <th scope="col" className={cn(HEAD, "w-56")}>
                <span className="sr-only">Sessions</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {users.map((user) => (
              <UserRow key={user.id} user={user} filters={params} isSelf={user.id === viewer.userId} now={now} />
            ))}
          </tbody>
        </table>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-5">
      <div className="flex flex-wrap items-end gap-3">
        <UserSearch value={filters.q} onChange={(q) => update({ q })} />
        <SelectField
          label="Role"
          value={filters.role ?? ""}
          onChange={(event) => update({ role: ROLES.find((role) => role === event.target.value) ?? null })}
          className="w-[calc(50%-0.375rem)] sm:w-40"
        >
          <option value="">All roles</option>
          {ROLES.map((role) => (
            <option key={role} value={role}>
              {ROLE_LABELS[role]}
            </option>
          ))}
        </SelectField>
        {filtered && (
          <Button variant="ghost" onClick={() => update({ q: "", role: null })}>
            <X aria-hidden />
            Clear
          </Button>
        )}
        <p className="ml-auto self-end pb-2 text-md text-fg-muted" aria-live="polite">
          {query.isPlaceholderData
            ? "Updating…"
            : query.isSuccess &&
              `${users.length} ${users.length === 1 ? "user" : "users"} shown${query.hasNextPage ? ", more below" : ""}`}
        </p>
      </div>

      {results}

      {query.hasNextPage && (
        <div className="flex justify-center pt-2">
          <Button variant="secondary" onClick={() => void query.fetchNextPage()} disabled={query.isFetchingNextPage}>
            {query.isFetchingNextPage && <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" />}
            {query.isFetchingNextPage ? "Loading more users…" : "Load more users"}
          </Button>
        </div>
      )}
      {query.isError && users.length > 0 && (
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
