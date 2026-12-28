import { FlaskConical, Radio, Repeat } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import type { RunMode } from "@/lib/api/types";
import { modeLook, type ModeKind } from "@/lib/quality/mode";
import { cn } from "@/lib/utils";

const ICONS: Record<ModeKind, typeof Radio> = {
  live: Radio,
  replay: Repeat,
  fake_sourced: FlaskConical,
};

interface ModeBadgeProps {
  mode: RunMode;
  fakeSourced: boolean;
  className?: string;
}

/**
 * How a run reached the models: the badge ("Live", "Replay" or
 * "Fake-sourced") and, beside it, what that means for the run's numbers.
 */
export function ModeBadge({ mode, fakeSourced, className }: ModeBadgeProps) {
  const look = modeLook(mode, fakeSourced);
  const Icon = ICONS[look.kind];
  return (
    <span data-testid="mode-badge" data-mode={look.kind} className={cn("flex flex-wrap items-center gap-x-2 gap-y-1", className)}>
      <Badge tone={look.tone}>
        <Icon aria-hidden />
        {look.label}
      </Badge>
      <span className="text-xs text-fg-muted">{look.meaning}</span>
    </span>
  );
}
