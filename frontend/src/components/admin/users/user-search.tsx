"use client";

import { useEffect, useState } from "react";
import { Search } from "lucide-react";

/** How long typing must pause before the search reaches the URL (and the API). */
const SEARCH_DELAY_MS = 250;

/**
 * The search box. It shows every keystroke at once; the URL (and so the API
 * request) follows only when typing pauses.
 */
export function UserSearch({ value, onChange }: { value: string; onChange: (q: string) => void }) {
  const [draft, setDraft] = useState(value);
  const [synced, setSynced] = useState(value);
  if (value !== synced) {
    // The URL changed from outside (Clear, Back): show its search in the box.
    setSynced(value);
    setDraft(value);
  }
  useEffect(() => {
    if (draft === value) {
      return;
    }
    const timer = setTimeout(() => onChange(draft), SEARCH_DELAY_MS);
    return () => clearTimeout(timer);
  }, [draft, value, onChange]);

  return (
    <label className="relative min-w-60 flex-1 basis-72">
      <span className="sr-only">Search users</span>
      <Search aria-hidden className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-fg-muted" />
      <input
        type="search"
        value={draft}
        onChange={(event) => setDraft(event.target.value)}
        placeholder="Search by name or email"
        maxLength={100}
        className="h-10 w-full rounded-tile border border-grout-strong bg-surface-1 pr-3 pl-9 text-md text-fg placeholder:text-fg-muted"
      />
    </label>
  );
}
