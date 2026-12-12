import { Info, OctagonAlert, TriangleAlert, type LucideIcon } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { SEVERITY_LABELS, SEVERITY_TONES } from "@/lib/payroll/anomalies";
import type { Severity } from "@/lib/payroll/views";

const ICONS: Record<Severity, LucideIcon> = {
  high: OctagonAlert,
  medium: TriangleAlert,
  low: Info,
};

/** How serious an anomaly is, in a word and an icon as well as a colour. */
export function SeverityChip({ severity, count }: { severity: Severity; count?: number }) {
  const Icon = ICONS[severity];
  return (
    <Badge tone={SEVERITY_TONES[severity]} data-severity={severity}>
      <Icon aria-hidden />
      {count === undefined ? SEVERITY_LABELS[severity] : `${count} ${severity}`}
      {count === undefined && <span className="sr-only"> severity</span>}
    </Badge>
  );
}
