"use client";

import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { LayoutGrid, Rows3, Search, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/select-field";
import { departmentsOptions, locationsOptions } from "@/lib/people/queries";
import { cn } from "@/lib/utils";

import { STATUS_LABELS } from "./person-status";
import { STATUSES, hasActiveFilters, type DirectoryView, type PeopleFilters } from "./people-filters";

/** How long typing must pause before the search reaches the URL (and the API). */
const SEARCH_DELAY_MS = 250;

const SORT_LABELS = { name: "Name", code: "Employee code", join_date: "Start date" } as const;

interface PeopleToolbarProps {
  filters: PeopleFilters;
  onChange: (change: Partial<PeopleFilters>) => void;
}

/** The search box, the filters and the sort order, in one row above the results. */
export function PeopleToolbar({ filters, onChange }: PeopleToolbarProps) {
  const departments = useQuery(departmentsOptions());
  const locations = useQuery(locationsOptions());

  // The box shows every keystroke at once; the URL follows when typing pauses.
  const [draft, setDraft] = useState(filters.q);
  const [syncedQuery, setSyncedQuery] = useState(filters.q);
  if (filters.q !== syncedQuery) {
    // The URL changed from outside (Clear, Back): show its search in the box.
    setSyncedQuery(filters.q);
    setDraft(filters.q);
  }
  useEffect(() => {
    if (draft === filters.q) {
      return;
    }
    const timer = setTimeout(() => onChange({ q: draft }), SEARCH_DELAY_MS);
    return () => clearTimeout(timer);
  }, [draft, filters.q, onChange]);

  return (
    <div className="flex flex-wrap items-end gap-3">
      <label className="relative min-w-60 flex-1 basis-72">
        <span className="sr-only">Search people</span>
        <Search aria-hidden className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-fg-muted" />
        <input
          type="search"
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          placeholder="Search by name, code, email, title or skill"
          maxLength={100}
          className="h-10 w-full rounded-tile border border-grout-strong bg-surface-1 pr-3 pl-9 text-md text-fg placeholder:text-fg-muted"
        />
      </label>

      <SelectField
        label="Department"
        value={filters.department ?? ""}
        onChange={(event) => onChange({ department: event.target.value || null })}
        className="w-[calc(50%-0.375rem)] sm:w-40"
      >
        <option value="">All departments</option>
        {departments.data?.map((department) => (
          <option key={department.id} value={department.id}>
            {department.name}
          </option>
        ))}
      </SelectField>

      <SelectField
        label="Location"
        value={filters.location ?? ""}
        onChange={(event) => onChange({ location: event.target.value || null })}
        className="w-[calc(50%-0.375rem)] sm:w-40"
      >
        <option value="">All locations</option>
        {locations.data?.map((location) => (
          <option key={location.id} value={location.id}>
            {location.name}
          </option>
        ))}
      </SelectField>

      <SelectField
        label="Status"
        value={filters.status ?? ""}
        onChange={(event) => {
          const value = STATUSES.find((status) => status === event.target.value) ?? null;
          onChange({ status: value });
        }}
        className="w-[calc(50%-0.375rem)] sm:w-36"
      >
        <option value="">Current staff</option>
        {STATUSES.map((status) => (
          <option key={status} value={status}>
            {STATUS_LABELS[status]}
          </option>
        ))}
      </SelectField>

      <SelectField
        label="Sort by"
        value={filters.sort}
        onChange={(event) => {
          const value = event.target.value;
          onChange({ sort: value === "code" || value === "join_date" ? value : "name" });
        }}
        className="w-[calc(50%-0.375rem)] sm:w-36"
      >
        {Object.entries(SORT_LABELS).map(([value, label]) => (
          <option key={value} value={value}>
            {label}
          </option>
        ))}
      </SelectField>

      {hasActiveFilters(filters) && (
        <Button
          variant="ghost"
          onClick={() => {
            setDraft("");
            onChange({ q: "", department: null, location: null, status: null });
          }}
        >
          <X aria-hidden />
          Clear
        </Button>
      )}

    </div>
  );
}

/** Table or tiles: two radio buttons styled as one segmented switch. */
export function ViewSwitch({ view, onChange }: { view: DirectoryView; onChange: (view: DirectoryView) => void }) {
  return (
    <fieldset className="inline-flex rounded-tile border border-grout bg-surface-1 p-0.5">
      <legend className="sr-only">Show people as</legend>
      {(
        [
          { value: "table", label: "Table", icon: Rows3 },
          { value: "grid", label: "Tiles", icon: LayoutGrid },
        ] as const
      ).map(({ value, label, icon: Icon }) => (
        <label
          key={value}
          className={cn(
            "flex h-8 cursor-pointer items-center gap-1.5 rounded-[8px] px-3 text-md text-fg-muted transition-colors duration-hover",
            "hover:text-fg has-checked:bg-surface-3 has-checked:text-fg has-checked:shadow-glaze",
            "has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-(--focus-ring)",
          )}
        >
          <input
            type="radio"
            name="directory-view"
            value={value}
            checked={view === value}
            onChange={() => onChange(value)}
            className="sr-only"
          />
          <Icon aria-hidden className="size-4" strokeWidth={1.75} />
          {label}
        </label>
      ))}
    </fieldset>
  );
}
