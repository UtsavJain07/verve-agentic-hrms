"use client";

import { UserMinus, UserPlus, Users } from "lucide-react";

import { SegmentedChoice, type Choice } from "@/components/ui/segmented-choice";
import { SelectField } from "@/components/ui/select-field";
import { KIND_FILTERS, STATUS_FILTERS, asStatusFilter, type BoardFilters, type KindFilter } from "@/lib/onboarding/board";

const KIND_ICONS = { all: Users, onboarding: UserPlus, offboarding: UserMinus } as const;

const KIND_CHOICES: readonly Choice<KindFilter>[] = KIND_FILTERS.map((filter) => ({ ...filter, icon: KIND_ICONS[filter.value] }));

export interface BoardFiltersBarProps {
  filters: BoardFilters;
  onChange: (filters: BoardFilters) => void;
}

/** Joining, leaving or both, and which status: the bar above the board. */
export function BoardFiltersBar({ filters, onChange }: BoardFiltersBarProps) {
  return (
    <div className="flex flex-wrap items-end gap-4">
      <SegmentedChoice<KindFilter>
        legend="Whose checklists"
        hideLegend
        choices={KIND_CHOICES}
        value={filters.kind}
        onChange={(kind) => onChange({ ...filters, kind })}
        className="w-full sm:w-auto"
      />
      <SelectField
        label="Status"
        value={filters.status}
        onChange={(event) => onChange({ ...filters, status: asStatusFilter(event.target.value) })}
        className="w-full sm:w-48"
      >
        {STATUS_FILTERS.map((filter) => (
          <option key={filter.value} value={filter.value}>
            {filter.label}
          </option>
        ))}
      </SelectField>
    </div>
  );
}
