import { BadgeCheck, CircleX, Handshake, Inbox, MessagesSquare, ScanSearch, Undo2, type LucideIcon } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { STAGE } from "@/lib/recruiting/stages";
import type { Stage } from "@/lib/recruiting/types";

export const STAGE_ICONS: Record<Stage, LucideIcon> = {
  applied: Inbox,
  screening: ScanSearch,
  interview: MessagesSquare,
  offer: Handshake,
  hired: BadgeCheck,
  rejected: CircleX,
  withdrawn: Undo2,
};

/** Where an application stands, in words with an icon (never by colour alone). */
export function StageBadge({ stage, className }: { stage: Stage; className?: string }) {
  const Icon = STAGE_ICONS[stage];
  return (
    <Badge tone={STAGE[stage].tone} className={className} data-testid="stage-badge" data-stage={stage}>
      <Icon aria-hidden />
      {STAGE[stage].label}
    </Badge>
  );
}
