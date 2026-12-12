import { CircleCheck, CircleDot, CircleSlash, FilePen, Hourglass, Lock, PenLine, Target, type LucideIcon } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { CYCLE_STATUS, GOAL_STATUS, REVIEW_STATUS } from "@/lib/performance/labels";
import type { CycleStatus, GoalStatus, ReviewStatus } from "@/lib/performance/types";

/*
 * Statuses as chips: a word, an icon and a tone together, so none of them is
 * told by colour alone.
 */

const GOAL_ICONS: Record<GoalStatus, LucideIcon> = { active: Target, done: CircleCheck, dropped: CircleSlash };
const REVIEW_ICONS: Record<ReviewStatus, LucideIcon> = { self_pending: PenLine, manager_pending: Hourglass, completed: CircleCheck };
const CYCLE_ICONS: Record<CycleStatus, LucideIcon> = { draft: FilePen, active: CircleDot, closed: Lock };

export function GoalStatusBadge({ status }: { status: GoalStatus }) {
  const { label, tone } = GOAL_STATUS[status];
  const Icon = GOAL_ICONS[status];
  return (
    <Badge tone={tone} data-status={status}>
      <Icon aria-hidden />
      {label}
    </Badge>
  );
}

export function ReviewStatusBadge({ status }: { status: ReviewStatus }) {
  const { label, tone } = REVIEW_STATUS[status];
  const Icon = REVIEW_ICONS[status];
  return (
    <Badge tone={tone} data-status={status}>
      <Icon aria-hidden />
      {label}
    </Badge>
  );
}

export function CycleStatusBadge({ status }: { status: CycleStatus }) {
  const { label, tone } = CYCLE_STATUS[status];
  const Icon = CYCLE_ICONS[status];
  return (
    <Badge tone={tone} data-status={status}>
      <Icon aria-hidden />
      {label}
    </Badge>
  );
}
