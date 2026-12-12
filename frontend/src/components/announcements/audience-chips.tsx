import { Building2, Globe, MapPin } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import type { AudienceView } from "@/lib/announcements/types";

/** Chips shown before "and N more". */
const SHOWN = 4;

/** Who a post is for: everyone, or the departments or offices it names. */
export function AudienceChips({ audience }: { audience: AudienceView }) {
  if (audience.kind === "everyone") {
    return (
      <ul aria-label="Audience" className="flex flex-wrap gap-1.5">
        <li>
          <Badge>
            <Globe aria-hidden />
            Everyone
          </Badge>
        </li>
      </ul>
    );
  }
  const Icon = audience.kind === "departments" ? Building2 : MapPin;
  const hidden = audience.labels.length - SHOWN;
  return (
    <ul aria-label={audience.kind === "departments" ? "Audience: departments" : "Audience: offices"} className="flex flex-wrap gap-1.5">
      {audience.labels.slice(0, SHOWN).map((label) => (
        <li key={label}>
          <Badge>
            <Icon aria-hidden />
            {label}
          </Badge>
        </li>
      ))}
      {hidden > 0 && (
        <li>
          <Badge tone="upcoming">and {hidden} more</Badge>
        </li>
      )}
    </ul>
  );
}
