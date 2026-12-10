import type { EmploymentType } from "@/lib/api/types";

/** How each kind of employment is named in the interface. */
export const EMPLOYMENT_TYPE_LABELS: Record<EmploymentType, string> = {
  full_time: "Full time",
  part_time: "Part time",
  contract: "Fixed-term contract",
  intern: "Intern",
};
