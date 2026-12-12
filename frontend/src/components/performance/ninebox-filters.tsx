"use client";

import { SelectField } from "@/components/ui/select-field";
import { newestFirst } from "@/lib/performance/cycles";
import { CYCLE_STATUS } from "@/lib/performance/labels";
import type { CycleView } from "@/lib/performance/types";

interface NineBoxFiltersProps {
  /** The cycles that can be calibrated: active and closed ones (drafts have no reviews yet). */
  cycles: readonly CycleView[];
  cycleId: string;
  onCycleChange: (cycleId: string) => void;
  /** HR's department filter; left out for managers, whose board is their own team. */
  departments?: readonly { id: string; name: string }[];
  /** The department shown, or "" for all. */
  departmentId?: string;
  onDepartmentChange?: (departmentId: string) => void;
}

/** Which cycle the 9-box shows and, for HR, which department. */
export function NineBoxFilters({ cycles, cycleId, onCycleChange, departments, departmentId = "", onDepartmentChange }: NineBoxFiltersProps) {
  return (
    <div className="flex flex-wrap items-end gap-4">
      <SelectField label="Review cycle" value={cycleId} onChange={(event) => onCycleChange(event.target.value)} className="w-full sm:w-56">
        {newestFirst(cycles.filter((cycle) => cycle.status !== "draft")).map((cycle) => (
          <option key={cycle.id} value={cycle.id}>
            {cycle.name} ({CYCLE_STATUS[cycle.status].label.toLowerCase()})
          </option>
        ))}
      </SelectField>
      {departments && onDepartmentChange && (
        <SelectField label="Department" value={departmentId} onChange={(event) => onDepartmentChange(event.target.value)} className="w-full sm:w-56">
          <option value="">Every department</option>
          {[...departments]
            .sort((a, b) => a.name.localeCompare(b.name))
            .map((department) => (
              <option key={department.id} value={department.id}>
                {department.name}
              </option>
            ))}
        </SelectField>
      )}
    </div>
  );
}
