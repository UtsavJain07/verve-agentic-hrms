"use client";

import { useRef, useState } from "react";
import { Command } from "cmdk";
import { Search, X } from "lucide-react";

import { FieldMessages, describedBy } from "@/components/ui/field-message";
import { TileAvatar } from "@/components/verve/tile-avatar";
import { MIN_SEARCH_LENGTH, usePeopleSearch } from "@/lib/people/use-people-search";

import type { ManagerChoice } from "./hire-schema";
import styles from "./manager-picker.module.css";

/** What the search found, in words, or null before there is anything to say. */
function searchStatus(query: string, searching: boolean, found: number): string | null {
  if (query.length < MIN_SEARCH_LENGTH) {
    return null;
  }
  if (searching) {
    return "Searching the directory…";
  }
  return found === 0 ? `No one matches “${query}”.` : null;
}

interface ManagerPickerProps {
  /** The id the field's tip and error hang off. */
  id: string;
  value: ManagerChoice | null;
  onChange: (manager: ManagerChoice | null) => void;
  /** react-hook-form's ref callback, so an error can move focus to the search box. */
  inputRef?: (node: HTMLInputElement | null) => void;
  hint?: string;
  error?: string;
}

/**
 * Picks a manager by searching the directory: type a name, code or title,
 * then choose with the arrow keys and Enter (or a click). The choice shows as
 * a card with a button to remove it.
 */
export function ManagerPicker({ id, value, onChange, inputRef, hint, error }: ManagerPickerProps) {
  const [search, setSearch] = useState("");
  const { people, searching } = usePeopleSearch(search);
  // After a choice or a removal the control under the keyboard disappears, so focus moves on purpose.
  const focusNext = useRef<"remove" | "search" | null>(null);

  function choose(manager: ManagerChoice) {
    focusNext.current = "remove";
    setSearch("");
    onChange(manager);
  }

  function remove() {
    focusNext.current = "search";
    onChange(null);
  }

  if (value !== null) {
    return (
      <div className="flex min-w-0 flex-col gap-1.5">
        <span id={`${id}-label`} className="text-sm text-fg-muted">
          Manager (optional)
        </span>
        <div
          role="group"
          aria-labelledby={`${id}-label`}
          aria-describedby={describedBy(id, hint, error)}
          className="flex h-12 items-center gap-3 rounded-tile border border-grout-strong bg-surface-1 pr-1.5 pl-2"
        >
          <TileAvatar name={value.name} color={value.tile_color} size="sm" />
          <span className="flex min-w-0 flex-1 flex-col">
            <span className="truncate text-md text-fg">{value.name}</span>
            <span className="truncate text-xs text-fg-muted">
              {value.title} · {value.code}
            </span>
          </span>
          <button
            type="button"
            onClick={remove}
            ref={(node) => {
              if (node && focusNext.current === "remove") {
                focusNext.current = null;
                node.focus();
              }
            }}
            aria-label={`Remove ${value.name} as manager`}
            className="grid size-9 shrink-0 cursor-pointer place-items-center rounded-[8px] text-fg-muted transition-colors duration-hover hover:bg-surface-3 hover:text-fg"
          >
            <X aria-hidden className="size-4" />
          </button>
        </div>
        <FieldMessages id={id} hint={hint} error={error} />
      </div>
    );
  }

  const query = search.trim();
  return (
    <Command shouldFilter={false} loop label="Manager (optional)" className={styles.picker}>
      {/* cmdk names the search box with a hidden label of its own; this is its visible twin. */}
      <span aria-hidden className="mb-1.5 block text-sm text-fg-muted">
        Manager (optional)
      </span>
      <div className="relative">
        <Search aria-hidden className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-fg-muted" />
        <Command.Input
          ref={(node) => {
            inputRef?.(node);
            if (node && focusNext.current === "search") {
              focusNext.current = null;
              node.focus();
            }
          }}
          value={search}
          onValueChange={setSearch}
          onKeyDown={(event) => {
            // Escape clears a search first; with an empty box it is left to the dialog.
            if (event.key === "Escape" && search !== "") {
              setSearch("");
            }
          }}
          placeholder="Search by name, code or title"
          aria-invalid={error ? true : undefined}
          aria-describedby={describedBy(id, hint, error)}
          className="h-10 w-full rounded-tile border border-grout-strong bg-surface-1 pr-3 pl-9 text-md text-fg placeholder:text-fg-muted aria-invalid:border-vermilion"
        />
      </div>
      <Command.List label="Matching people">
        {query.length >= MIN_SEARCH_LENGTH &&
          people.map((person) => (
            <Command.Item key={person.id} value={person.id} onSelect={() => choose(person)}>
              <TileAvatar name={person.name} color={person.tile_color} size="sm" />
              <span className="flex min-w-0 flex-col">
                <span className="truncate text-md text-fg">{person.name}</span>
                <span className="truncate text-xs text-fg-muted">
                  {person.title} · {person.department.name}
                </span>
              </span>
              <span className="ml-auto font-mono text-xs text-fg-muted">{person.code}</span>
            </Command.Item>
          ))}
      </Command.List>
      {/* Outside the list, which may only hold people; always present, so screen readers announce changes. */}
      <p role="status" className="text-sm text-fg-muted not-empty:mt-1.5">
        {searchStatus(query, searching, people.length)}
      </p>
      <div className="flex flex-col gap-1.5 not-empty:mt-1.5">
        <FieldMessages id={id} hint={hint} error={error} />
      </div>
    </Command>
  );
}
