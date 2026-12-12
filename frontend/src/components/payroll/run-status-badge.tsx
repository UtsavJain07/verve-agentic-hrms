import { BadgeCheck, Calculator, Eye, FilePen, LoaderCircle, Stamp, type LucideIcon } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { RUN_STATUS_LABELS, RUN_STATUS_TONES } from "@/lib/payroll/status";
import type { RunStatus } from "@/lib/payroll/views";

const ICONS: Record<RunStatus, LucideIcon> = {
  draft: FilePen,
  computing: LoaderCircle,
  computed: Calculator,
  in_review: Eye,
  finalized: Stamp,
  paid: BadgeCheck,
};

/** Where a run stands, in words with an icon (never by colour alone). */
export function RunStatusBadge({ status, className }: { status: RunStatus; className?: string }) {
  const Icon = ICONS[status];
  return (
    <Badge tone={RUN_STATUS_TONES[status]} className={className} data-testid="run-status" data-status={status}>
      <Icon aria-hidden className={status === "computing" ? "animate-spin motion-reduce:animate-none" : undefined} />
      {RUN_STATUS_LABELS[status]}
    </Badge>
  );
}
