"use client";

import type { ReactNode } from "react";
import { Globe, UserRound, Users } from "lucide-react";

import { SegmentedChoice, type Choice } from "@/components/ui/segmented-choice";
import { SelectField } from "@/components/ui/select-field";
import { newestFirst } from "@/lib/performance/cycles";
import { CYCLE_STATUS, GOAL_SCOPE } from "@/lib/performance/labels";
import type { CycleView, GoalScope } from "@/lib/performance/types";

const SCOPE_ICONS = { mine: UserRound, team: Users, all: Globe } as const;

interface GoalFiltersProps {
  /** The views the viewer may switch between: everyone has "mine", managers "team", HR and admins "all". */
  scopes: readonly GoalScope[];
  scope: GoalScope;
  onScopeChange: (scope: GoalScope) => void;
  cycles: readonly CycleView[];
  /** The cycle shown, or "" for goals of every cycle. */
  cycleId: string;
  onCycleChange: (cycleId: string) => void;
  /** More filters for the "all" view, such as a person search. */
  children?: ReactNode;
}

/** Whose goals, and from which cycle: the bar above the goal cards. */
export function GoalFilters({ scopes, scope, onScopeChange, cycles, cycleId, onCycleChange, children }: GoalFiltersProps) {
  const choices: Choice<GoalScope>[] = scopes.map((value) => ({ value, label: GOAL_SCOPE[value], icon: SCOPE_ICONS[value] }));
  return (
    <div className="flex flex-wrap items-end gap-4">
      {choices.length > 1 && (
        <SegmentedChoice legend="Whose goals" hideLegend choices={choices} value={scope} onChange={onScopeChange} className="w-full sm:w-auto" />
      )}
      <SelectField label="Review cycle" value={cycleId} onChange={(event) => onCycleChange(event.target.value)} className="w-full sm:w-56">
        <option value="">Every cycle</option>
        {newestFirst(cycles).map((cycle) => (
          <option key={cycle.id} value={cycle.id}>
            {cycle.name} ({CYCLE_STATUS[cycle.status].label.toLowerCase()})
          </option>
        ))}
      </SelectField>
      {children && <div className="w-full sm:w-72">{children}</div>}
    </div>
  );
}
