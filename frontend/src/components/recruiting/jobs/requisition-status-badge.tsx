import { Archive, CircleDot, CirclePause, FilePen, Hourglass, type LucideIcon } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { REQUISITION_STATUS } from "@/lib/recruiting/requisitions";
import type { RequisitionStatus } from "@/lib/recruiting/types";

const STATUS_ICONS: Record<RequisitionStatus, LucideIcon> = {
  draft: FilePen,
  pending_approval: Hourglass,
  open: CircleDot,
  on_hold: CirclePause,
  closed: Archive,
};

/** Where a job stands, in words with an icon (never by colour alone). */
export function RequisitionStatusBadge({ status, className }: { status: RequisitionStatus; className?: string }) {
  const Icon = STATUS_ICONS[status];
  return (
    <Badge tone={REQUISITION_STATUS[status].tone} className={className} data-testid="requisition-status" data-status={status}>
      <Icon aria-hidden />
      {REQUISITION_STATUS[status].label}
    </Badge>
  );
}
