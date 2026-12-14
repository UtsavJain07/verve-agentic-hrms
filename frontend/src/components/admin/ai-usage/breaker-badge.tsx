import { CircleCheck, CircleX, CircleDot } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { BREAKER_LABELS, type BreakerState } from "@/lib/ai/usage";

/** The provider endpoint's breaker: closed is healthy, open is skipped, half open is being probed. */
export function BreakerBadge({ state }: { state: BreakerState }) {
  const tone = state === "closed" ? "success" : state === "open" ? "danger" : "warning";
  const Icon = state === "closed" ? CircleCheck : state === "open" ? CircleX : CircleDot;
  return (
    <Badge tone={tone} data-testid="ai-usage-breaker" data-state={state}>
      <Icon aria-hidden />
      <span className="sr-only">Breaker </span>
      {BREAKER_LABELS[state]}
    </Badge>
  );
}
