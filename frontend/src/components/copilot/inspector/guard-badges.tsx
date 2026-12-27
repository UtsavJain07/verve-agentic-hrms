import { Badge } from "@/components/ui/badge";
import { guardBadges, type GuardFlag } from "@/lib/copilot/guard";

import { GUARD_TONE_ICONS, GuardBadges } from "../guard-badges";

/**
 * A step row's badges while it is folded: the labels alone. The row itself
 * is the disclosure (a button inside it would be a control inside a
 * control), so opening it shows the same badges with their details.
 */
export function StepGuardSummary({ flags }: { flags: readonly GuardFlag[] }) {
  const badges = guardBadges(flags);
  if (badges.length === 0) {
    return null;
  }
  return (
    <span className="flex shrink-0 flex-wrap gap-1" data-testid="step-guard-badges">
      {badges.map((badge) => {
        const Icon = GUARD_TONE_ICONS[badge.tone];
        return (
          <Badge key={badge.key} tone={badge.tone} data-check={badge.check} data-action={badge.action}>
            <Icon aria-hidden />
            {badge.label}
          </Badge>
        );
      })}
    </span>
  );
}

/** An open step's safety checks: the badges, each disclosing what it means and what the check found. */
export function StepGuards({ flags }: { flags: readonly GuardFlag[] }) {
  if (flags.length === 0) {
    return null;
  }
  return (
    <section className="flex flex-col gap-2" data-testid="step-guards">
      <h4 className="text-sm font-medium text-fg">Safety checks</h4>
      <GuardBadges flags={flags} label="Safety checks in this step" />
    </section>
  );
}
