import { CircleAlert, FlaskConical, ShieldExclamationPoint } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { FLAG_LABELS, FLAG_TONES, orderedFlags, type ScreeningFlag } from "@/lib/recruiting/screening";

/**
 * What a reviewer should know about a screening, as chips: the warning about
 * text aimed at an AI first, with its shield, then the rest. Each chip says
 * it in words; the colour only repeats it.
 */
export function FlagBadges({ flags }: { flags: readonly ScreeningFlag[] }) {
  return (
    <>
      {orderedFlags(flags).map((flag) => (
        <Badge key={flag} tone={FLAG_TONES[flag]} data-flag={flag}>
          {flag === "injection_suspected" ? <ShieldExclamationPoint aria-hidden /> : <CircleAlert aria-hidden />}
          {FLAG_LABELS[flag]}
        </Badge>
      ))}
    </>
  );
}

/** The chip on anything the test model answered: its scores test the plumbing, not the applicants. */
export function TestModelChip() {
  return (
    <Badge tone="upcoming" data-testid="test-model">
      <FlaskConical aria-hidden />
      Test model
    </Badge>
  );
}
