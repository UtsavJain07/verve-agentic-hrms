"use client";

import { useId, useState } from "react";
import { Search, X } from "lucide-react";

import { TileAvatar } from "@/components/verve/tile-avatar";
import { MIN_SEARCH_LENGTH, usePeopleSearch } from "@/lib/people/use-people-search";
import { toPersonView } from "@/lib/performance/mappers";
import type { PersonView } from "@/lib/performance/types";

interface PersonFilterProps {
  /** The person the list is narrowed to, or null for everyone. */
  value: PersonView | null;
  onChange: (person: PersonView | null) => void;
  label?: string;
}

/**
 * Narrows a list to one person, found by searching the directory. The
 * matches are a short list of buttons under the search box; the choice then
 * shows as a chip with a button to clear it.
 */
export function PersonFilter({ value, onChange, label = "Person" }: PersonFilterProps) {
  const id = useId();
  const [search, setSearch] = useState("");
  const { people, searching } = usePeopleSearch(search);
  const query = search.trim();

  if (value !== null) {
    return (
      <div className="flex min-w-0 flex-col gap-1.5">
        <span className="text-sm text-fg-muted">{label}</span>
        <span className="flex h-10 items-center gap-2 rounded-tile border border-grout-strong bg-surface-1 pr-1 pl-2">
          <TileAvatar name={value.name} color={value.tileColor} size="xs" />
          <span className="min-w-0 flex-1 truncate text-md text-fg">{value.name}</span>
          <button
            type="button"
            onClick={() => onChange(null)}
            aria-label={`Show everyone, not only ${value.name}`}
            className="grid size-8 shrink-0 cursor-pointer place-items-center rounded-[8px] text-fg-muted transition-colors duration-hover hover:bg-surface-3 hover:text-fg"
          >
            <X aria-hidden className="size-4" />
          </button>
        </span>
      </div>
    );
  }

  const status = query.length < MIN_SEARCH_LENGTH ? "" : searching ? "Searching the directory…" : people.length === 0 ? `No one matches “${query}”.` : "";
  return (
    <div className="flex min-w-0 flex-col">
      <label htmlFor={`${id}-search`} className="mb-1.5 text-sm text-fg-muted">
        {label}
      </label>
      <span className="relative">
        <Search aria-hidden className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-fg-muted" />
        <input
          id={`${id}-search`}
          type="search"
          autoComplete="off"
          value={search}
          onChange={(event) => setSearch(event.target.value)}
          placeholder="Search by name"
          aria-describedby={`${id}-status`}
          className="h-10 w-full rounded-tile border border-grout-strong bg-surface-1 pr-3 pl-9 text-md text-fg placeholder:text-fg-muted"
        />
      </span>
      {/* Always in the page, so screen readers hear the words when they change. */}
      <p id={`${id}-status`} role="status" className="mt-1 text-xs text-fg-muted">
        {status}
      </p>
      {query.length >= MIN_SEARCH_LENGTH && people.length > 0 && (
        <ul aria-label="Matching people" className="mt-1 flex flex-col gap-0.5 rounded-tile border border-grout-strong bg-surface-2 p-1 shadow-glaze">
          {people.map((person) => (
            <li key={person.id}>
              <button
                type="button"
                onClick={() => {
                  setSearch("");
                  onChange(toPersonView(person));
                }}
                className="flex w-full cursor-pointer items-center gap-2.5 rounded-[8px] px-2 py-1.5 text-left transition-colors duration-hover hover:bg-surface-3"
              >
                <TileAvatar name={person.name} color={person.tile_color} size="xs" />
                <span className="flex min-w-0 flex-col">
                  <span className="truncate text-md text-fg">{person.name}</span>
                  <span className="truncate text-xs text-fg-muted">
                    {person.title} · {person.department.name}
                  </span>
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
