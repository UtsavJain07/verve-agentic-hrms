import { Search } from "lucide-react";

import { SelectField } from "@/components/ui/select-field";
import { CATEGORIES, CATEGORY_LABELS } from "@/lib/knowledge/labels";
import type { DocumentCategory } from "@/lib/knowledge/types";

/** Which policies the library lists. */
export interface LibraryFilterValues {
  /** The category shown, or "" for every one. */
  category: DocumentCategory | "";
  /** Words the title must contain, or "" for any title. */
  q: string;
  /** For the people who manage policies: drafts or archived ones as well; "" for the published ones only. */
  include: "" | "drafts" | "archived";
}

export const NO_LIBRARY_FILTERS: LibraryFilterValues = { category: "", q: "", include: "" };

/** Where the library starts: managers see drafts too, since that is where an upload waits. */
export function startingFilters(manages: boolean): LibraryFilterValues {
  return manages ? { ...NO_LIBRARY_FILTERS, include: "drafts" } : NO_LIBRARY_FILTERS;
}

export function isFiltered(value: LibraryFilterValues): boolean {
  return value.category !== "" || value.q.trim() !== "";
}

interface LibraryFiltersProps {
  value: LibraryFilterValues;
  onChange: (value: LibraryFilterValues) => void;
  /** Whether the viewer manages policies, and so may list drafts and archived ones. */
  manages: boolean;
}

/** The library's filters: a category, words from the title and, for managers, which policies to list. */
export function LibraryFilters({ value, onChange, manages }: LibraryFiltersProps) {
  return (
    <div role="search" aria-label="Policies" className="flex flex-wrap items-end gap-4" data-testid="library-filters">
      <div className="flex w-full min-w-0 flex-col gap-1.5 sm:w-72">
        <label htmlFor="policy-search" className="text-sm text-fg-muted">
          Find a policy
        </label>
        <span className="relative">
          <Search aria-hidden className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-fg-muted" />
          <input
            id="policy-search"
            type="search"
            value={value.q}
            onChange={(event) => onChange({ ...value, q: event.target.value })}
            placeholder="Words from its title"
            autoComplete="off"
            className="h-10 w-full rounded-tile border border-grout-strong bg-surface-1 pr-3 pl-9 text-md text-fg placeholder:text-fg-muted"
          />
        </span>
      </div>
      <SelectField
        label="Category"
        value={value.category}
        onChange={(event) => onChange({ ...value, category: event.target.value as DocumentCategory | "" })}
        className="w-full sm:w-56"
      >
        <option value="">Every category</option>
        {CATEGORIES.map((category) => (
          <option key={category} value={category}>
            {CATEGORY_LABELS[category]}
          </option>
        ))}
      </SelectField>
      {manages && (
        <SelectField
          label="Show"
          value={value.include}
          onChange={(event) => onChange({ ...value, include: event.target.value as LibraryFilterValues["include"] })}
          className="w-full sm:w-56"
        >
          <option value="">Published policies</option>
          <option value="drafts">With drafts</option>
          <option value="archived">With archived</option>
        </SelectField>
      )}
    </div>
  );
}
