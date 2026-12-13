"use client";

import { useEffect, useId, useRef, useState } from "react";
import { X } from "lucide-react";

import { FieldMessages, describedBy } from "@/components/ui/field-message";
import { TileAvatar } from "@/components/verve/tile-avatar";
import type { EmployeeCard } from "@/lib/api/types";
import { MIN_SEARCH_LENGTH, usePeopleSearch } from "@/lib/people/use-people-search";
import type { PersonChoice } from "@/lib/recruiting/types";

function toChoice(person: EmployeeCard): PersonChoice {
  return { id: person.id, name: person.name, code: person.code, title: person.title, tile_color: person.tile_color };
}

interface PersonSearchFieldProps {
  label: string;
  value: PersonChoice | null;
  onChange: (person: PersonChoice | null) => void;
  hint?: string;
  error?: string;
  /** For the form library, to focus the field when the checks fail. */
  inputRef?: (node: HTMLInputElement | null) => void;
}

/**
 * One person chosen from the directory: type two letters of a name, code or
 * title, then choose from the list under the box. Once chosen, the person
 * shows with a button that takes them out again. Focus moves on purpose
 * after either, since the control under it disappears.
 */
export function PersonSearchField({ label, value, onChange, hint, error, inputRef }: PersonSearchFieldProps) {
  const id = useId();
  const [search, setSearch] = useState("");
  const { people, searching } = usePeopleSearch(search);
  const searchBox = useRef<HTMLInputElement | null>(null);
  const removeButton = useRef<HTMLButtonElement>(null);
  const focusNext = useRef<"remove" | "search" | null>(null);
  const query = search.trim();

  useEffect(() => {
    if (focusNext.current === "remove") {
      removeButton.current?.focus();
    } else if (focusNext.current === "search") {
      searchBox.current?.focus();
    }
    focusNext.current = null;
  }, [value]);

  if (value !== null) {
    return (
      <div className="flex min-w-0 flex-col gap-1.5">
        <span id={`${id}-label`} className="text-sm text-fg-muted">
          {label}
        </span>
        <div role="group" aria-labelledby={`${id}-label`} className="flex items-center gap-3 rounded-tile border border-grout-strong bg-surface-1 px-3 py-2">
          <TileAvatar name={value.name} color={value.tile_color} size="xs" />
          <span className="min-w-0 flex-1 truncate text-md text-fg">
            {value.name}
            {value.title && <span className="text-fg-muted"> · {value.title}</span>}
          </span>
          <button
            ref={removeButton}
            type="button"
            aria-label={`Remove ${value.name}`}
            onClick={() => {
              focusNext.current = "search";
              onChange(null);
            }}
            className="grid size-7 shrink-0 cursor-pointer place-items-center rounded-[6px] text-fg-muted hover:bg-fg/6 hover:text-fg"
          >
            <X aria-hidden className="size-4" />
          </button>
        </div>
        <FieldMessages id={id} hint={hint} error={error} />
      </div>
    );
  }

  return (
    <div className="flex min-w-0 flex-col gap-1.5">
      <label htmlFor={id} className="text-sm text-fg-muted">
        {label}
      </label>
      <input
        ref={(node) => {
          searchBox.current = node;
          inputRef?.(node);
        }}
        id={id}
        type="search"
        autoComplete="off"
        placeholder="Search by name, code or title"
        value={search}
        onChange={(event) => setSearch(event.target.value)}
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy(id, hint, error)}
        className="h-10 w-full rounded-tile border border-grout-strong bg-surface-1 px-3 text-md text-fg placeholder:text-fg-muted aria-invalid:border-vermilion"
      />
      {query.length >= MIN_SEARCH_LENGTH && (
        <ul aria-label={`People matching ${query}`} className="flex flex-col gap-1" data-testid="person-results">
          {people.map((person) => (
            <li key={person.id}>
              <button
                type="button"
                onClick={() => {
                  focusNext.current = "remove";
                  setSearch("");
                  onChange(toChoice(person));
                }}
                className="flex w-full cursor-pointer items-center gap-3 rounded-tile px-2 py-1.5 text-left hover:bg-fg/6"
              >
                <TileAvatar name={person.name} color={person.tile_color} size="xs" />
                <span className="min-w-0 flex-1 truncate text-md text-fg">
                  {person.name} <span className="text-fg-muted">· {person.title}</span>
                </span>
              </button>
            </li>
          ))}
          {!searching && people.length === 0 && <li className="px-2 py-1.5 text-sm text-fg-muted">No one matches.</li>}
        </ul>
      )}
      <FieldMessages id={id} hint={hint} error={error} />
    </div>
  );
}
