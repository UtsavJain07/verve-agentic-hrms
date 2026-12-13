"use client";

import { useId, useState } from "react";
import { Search } from "lucide-react";

import { FieldMessages } from "@/components/ui/field-message";
import { TileAvatar } from "@/components/verve/tile-avatar";
import { MIN_SEARCH_LENGTH, usePeopleSearch } from "@/lib/people/use-people-search";
import { toPersonView } from "@/lib/performance/mappers";
import type { PersonView } from "@/lib/performance/types";

interface PersonSearchProps {
  label: string;
  /** People already chosen: they are not offered again. */
  exclude: readonly string[];
  onPick: (person: PersonView) => void;
  /** A tip under the box. */
  hint?: string;
  error?: string;
}

/**
 * Finds someone in the directory: a search box, and the matches as a short
 * list of buttons under it. People who have left are never offered. The
 * line under the box says what the search found, for screen readers too.
 */
export function PersonSearch({ label, exclude, onPick, hint, error }: PersonSearchProps) {
  const id = useId();
  const [search, setSearch] = useState("");
  const { people, searching } = usePeopleSearch(search);
  const query = search.trim();
  const matches = people.filter((person) => person.status !== "exited" && !exclude.includes(person.id));
  const status = statusText(query, searching, matches.length);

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
          aria-invalid={error ? true : undefined}
          aria-describedby={[`${id}-status`, hint ? `${id}-hint` : null, error ? `${id}-error` : null].filter(Boolean).join(" ")}
          className="h-10 w-full rounded-tile border border-grout-strong bg-surface-1 pr-3 pl-9 text-md text-fg placeholder:text-fg-muted aria-invalid:border-vermilion"
        />
      </span>
      {/* Always in the page, so screen readers hear the words when they change. */}
      <p id={`${id}-status`} role="status" className="mt-1 text-xs text-fg-muted">
        {status}
      </p>
      {matches.length > 0 && (
        <ul aria-label="Matching people" className="mt-1 flex flex-col gap-0.5 rounded-tile border border-grout-strong bg-surface-2 p-1 shadow-glaze">
          {matches.map((person) => (
            <li key={person.id}>
              <button
                type="button"
                onClick={() => {
                  setSearch("");
                  onPick(toPersonView(person));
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
      <div className="mt-1 flex flex-col gap-1">
        <FieldMessages id={id} hint={hint} error={error} />
      </div>
    </div>
  );
}

function statusText(query: string, searching: boolean, found: number): string {
  if (query.length < MIN_SEARCH_LENGTH) {
    return "";
  }
  if (searching) {
    return "Searching the directory…";
  }
  return found === 0 ? `No one matches “${query}”.` : `${found} ${found === 1 ? "match" : "matches"}.`;
}
