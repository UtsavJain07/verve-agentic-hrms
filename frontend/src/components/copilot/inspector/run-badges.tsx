import {
  Ban,
  CircleCheck,
  CircleDashed,
  CircleDot,
  CircleX,
  Clock,
  Hourglass,
  LoaderCircle,
  MessageSquareText,
  PauseCircle,
  ShieldAlert,
  ShieldOff,
  ShieldX,
  Stamp,
  TriangleAlert,
  type LucideIcon,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import type { CopilotRunOutcome, CopilotRunStatus } from "@/lib/api/types";
import { flaggedCountText, type GuardFlag } from "@/lib/copilot/guard";
import { OUTCOME_LABELS, OUTCOME_TONES, RUN_STATUS_LABELS, RUN_STATUS_TONES } from "@/lib/copilot/inspector";

const STATUS_ICONS: Record<CopilotRunStatus, LucideIcon> = {
  queued: Clock,
  running: LoaderCircle,
  waiting_approval: Hourglass,
  completed: CircleCheck,
  failed: CircleX,
  interrupted: PauseCircle,
  cancelled: Ban,
};

const OUTCOME_ICONS: Record<CopilotRunOutcome, LucideIcon> = {
  answered: MessageSquareText,
  executed: Stamp,
  rejected: CircleDot,
  partial: TriangleAlert,
  degraded: CircleDashed,
  refused: ShieldOff,
  expired: Hourglass,
};

/** Where a run stands, in words with an icon (never by colour alone). */
export function RunStatusBadge({ status }: { status: CopilotRunStatus }) {
  const Icon = STATUS_ICONS[status];
  return (
    <Badge tone={RUN_STATUS_TONES[status]} data-testid="run-status" data-status={status}>
      <Icon aria-hidden className={status === "running" ? "animate-spin motion-reduce:animate-none" : undefined} />
      {RUN_STATUS_LABELS[status]}
    </Badge>
  );
}

/** How a finished run ended. */
export function OutcomeBadge({ outcome }: { outcome: CopilotRunOutcome }) {
  const Icon = OUTCOME_ICONS[outcome];
  return (
    <Badge tone={OUTCOME_TONES[outcome]} data-testid="run-outcome" data-outcome={outcome}>
      <Icon aria-hidden />
      {OUTCOME_LABELS[outcome]}
    </Badge>
  );
}

/** How many times the safety checks flagged something in the run; red when one blocked it. Nothing when none did. */
export function GuardCountBadge({ flags }: { flags: readonly GuardFlag[] }) {
  if (flags.length === 0) {
    return null;
  }
  const blocked = flags.some((flag) => flag.action === "block");
  const Icon = blocked ? ShieldX : ShieldAlert;
  return (
    <Badge tone={blocked ? "danger" : "warning"} data-testid="run-guard-count" data-count={flags.length}>
      <Icon aria-hidden />
      {flaggedCountText(flags.length)}
    </Badge>
  );
}
