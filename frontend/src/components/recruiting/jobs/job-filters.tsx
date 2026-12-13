import { SelectField } from "@/components/ui/select-field";
import { REQUISITION_STATUS, REQUISITION_STATUSES } from "@/lib/recruiting/requisitions";
import type { RequisitionStatus } from "@/lib/recruiting/types";

export interface JobFilterValues {
  /** The status shown, or "" for every status. */
  status: RequisitionStatus | "";
  /** The department shown, or "" for every department. */
  departmentId: string;
}

export const NO_JOB_FILTERS: JobFilterValues = { status: "", departmentId: "" };

interface JobFiltersProps {
  value: JobFilterValues;
  onChange: (value: JobFilterValues) => void;
  /** The departments to choose from; left out when the viewer's jobs are only their own. */
  departments?: readonly { id: string; name: string }[];
}

/** Which jobs the list shows: by status and, for HR, by department. */
export function JobFilters({ value, onChange, departments }: JobFiltersProps) {
  return (
    <div className="flex flex-wrap items-end gap-4" data-testid="job-filters">
      <SelectField label="Status" value={value.status} onChange={(event) => onChange({ ...value, status: event.target.value as RequisitionStatus | "" })} className="w-full sm:w-56">
        <option value="">Every status</option>
        {REQUISITION_STATUSES.map((status) => (
          <option key={status} value={status}>
            {REQUISITION_STATUS[status].label}
          </option>
        ))}
      </SelectField>
      {departments && (
        <SelectField label="Department" value={value.departmentId} onChange={(event) => onChange({ ...value, departmentId: event.target.value })} className="w-full sm:w-56">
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
