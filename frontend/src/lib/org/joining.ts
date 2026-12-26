import type { DashboardSummary } from "@/lib/api/types";
import { formatShortDate } from "@/lib/people/dates";

type JoiningDay = DashboardSummary["joining"][number];

/**
 * The people hired who have not started yet, as the Command Center says it
 * beside the headcount: "1 joining on 25 Nov", or "3 joining from 25 Nov"
 * when their start dates differ. They count in the headcount from their start
 * date. Null when nobody is waiting to start.
 */
export function joiningNote(joining: readonly JoiningDay[]): string | null {
  const first = joining[0];
  if (!first) return null;
  const people = joining.reduce((sum, day) => sum + day.people, 0);
  return `${people} joining ${joining.length === 1 ? "on" : "from"} ${formatShortDate(first.day)}`;
}
