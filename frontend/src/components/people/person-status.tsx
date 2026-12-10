import { CircleCheck, Clock, LogOut } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import type { EmployeeStatus } from "@/lib/api/types";

const STATUS = {
  active: { label: "Active", tone: "success", icon: CircleCheck },
  notice: { label: "Serving notice", tone: "warning", icon: Clock },
  exited: { label: "Left", tone: "neutral", icon: LogOut },
} as const;

/** Employment status as a chip: an icon and a word, never colour alone. */
export function PersonStatus({ status }: { status: EmployeeStatus }) {
  const { label, tone, icon: Icon } = STATUS[status];
  return (
    <Badge tone={tone}>
      <Icon aria-hidden />
      {label}
    </Badge>
  );
}

export const STATUS_LABELS: Record<EmployeeStatus, string> = {
  active: STATUS.active.label,
  notice: STATUS.notice.label,
  exited: STATUS.exited.label,
};
