"use client";

import { useId, useState } from "react";
import { ChevronDown, ShieldAlert, ShieldCheck, ShieldX, type LucideIcon } from "lucide-react";

import { badgeVariants } from "@/components/ui/badge";
import { guardBadges, guardExplanation, type GuardBadgeView, type GuardFlag, type GuardTone } from "@/lib/copilot/guard";
import { cn } from "@/lib/utils";

/** A shield that says how strong the action was: checked, held back, or blocked. */
export const GUARD_TONE_ICONS: Record<GuardTone, LucideIcon> = {
  neutral: ShieldCheck,
  warning: ShieldAlert,
  danger: ShieldX,
};

/**
 * What the safety checks did in a turn or a step: one badge per check and
 * action, each a button that shows what it means and the checks' own
 * details. Nothing shows when no check flagged anything.
 */
export function GuardBadges({ flags, label = "Safety checks" }: { flags: readonly GuardFlag[]; label?: string }) {
  const badges = guardBadges(flags);
  const [open, setOpen] = useState<string | null>(null);
  const baseId = useId();
  if (badges.length === 0) {
    return null;
  }
  const panelId = (badge: GuardBadgeView) => `${baseId}-${badge.check}-${badge.action}`;
  return (
    <div className="flex flex-col gap-2" data-testid="guard-badges">
      <ul aria-label={label} className="flex flex-wrap gap-1.5">
        {badges.map((badge) => {
          const Icon = GUARD_TONE_ICONS[badge.tone];
          const expanded = open === badge.key;
          return (
            <li key={badge.key}>
              <button
                type="button"
                aria-expanded={expanded}
                aria-controls={panelId(badge)}
                onClick={() => setOpen(expanded ? null : badge.key)}
                className={cn(badgeVariants({ tone: badge.tone }), "h-7 cursor-pointer hover:border-fg-muted")}
                data-testid="guard-badge"
                data-check={badge.check}
                data-action={badge.action}
              >
                <Icon aria-hidden />
                {badge.label}
                <ChevronDown aria-hidden className={cn("transition-transform duration-ui motion-reduce:transition-none", expanded && "rotate-180")} />
              </button>
            </li>
          );
        })}
      </ul>
      {badges.map((badge) => (
        <div
          key={badge.key}
          id={panelId(badge)}
          hidden={open !== badge.key}
          className="flex flex-col gap-1 rounded-tile border border-grout bg-surface-1 px-3 py-2 text-sm"
          data-testid="guard-detail"
        >
          <p className="text-fg">{guardExplanation(badge.check, badge.action)}</p>
          {badge.details.length > 0 && (
            <ul aria-label="What the check found" className="flex flex-col gap-0.5 text-fg-muted">
              {badge.details.map((detail) => (
                <li key={detail}>{detail}</li>
              ))}
            </ul>
          )}
        </div>
      ))}
    </div>
  );
}
