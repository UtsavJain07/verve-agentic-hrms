import { AlarmClock, Circle, CircleCheck, CircleDot, CircleSlash, SkipForward, UserMinus, UserPlus, type LucideIcon } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { CHECKLIST_KIND, CHECKLIST_STATUS, TASK_STATUS } from "@/lib/onboarding/labels";
import type { ChecklistKind, ChecklistStatus, TaskStatus } from "@/lib/onboarding/types";

/*
 * Kinds and statuses as chips: a word, an icon and a tone together, so none
 * of them is told by colour alone.
 */

const KIND_ICONS: Record<ChecklistKind, LucideIcon> = { onboarding: UserPlus, offboarding: UserMinus };
const CHECKLIST_ICONS: Record<ChecklistStatus, LucideIcon> = { active: CircleDot, completed: CircleCheck, cancelled: CircleSlash };
const TASK_ICONS: Record<TaskStatus, LucideIcon> = { open: Circle, done: CircleCheck, skipped: SkipForward };

export function ChecklistKindBadge({ kind }: { kind: ChecklistKind }) {
  const Icon = KIND_ICONS[kind];
  return (
    <Badge tone={kind === "onboarding" ? "brand" : "neutral"} data-kind={kind}>
      <Icon aria-hidden />
      {CHECKLIST_KIND[kind].label}
    </Badge>
  );
}

export function ChecklistStatusBadge({ status }: { status: ChecklistStatus }) {
  const { label, tone } = CHECKLIST_STATUS[status];
  const Icon = CHECKLIST_ICONS[status];
  return (
    <Badge tone={tone} data-status={status}>
      <Icon aria-hidden />
      {label}
    </Badge>
  );
}

export function TaskStatusBadge({ status }: { status: TaskStatus }) {
  const { label, tone } = TASK_STATUS[status];
  const Icon = TASK_ICONS[status];
  return (
    <Badge tone={tone} data-status={status}>
      <Icon aria-hidden />
      {label}
    </Badge>
  );
}

/** "Overdue", or "3 overdue" for a count of tasks. */
export function OverdueBadge({ count }: { count?: number }) {
  return (
    <Badge tone="warning" data-testid="overdue">
      <AlarmClock aria-hidden />
      {count === undefined ? "Overdue" : `${count} overdue`}
    </Badge>
  );
}
