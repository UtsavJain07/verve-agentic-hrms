import { Archive, BellRing, CalendarClock, CircleCheck, FilePen, Pin, type LucideIcon } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import type { AnnouncementStatus } from "@/lib/announcements/types";

/** An important post: everyone in its audience was told when it went out. */
export function ImportantBadge() {
  return (
    <Badge tone="warning" data-testid="important-badge">
      <BellRing aria-hidden />
      Important
    </Badge>
  );
}

export function PinnedBadge() {
  return (
    <Badge tone="brand">
      <Pin aria-hidden />
      Pinned
    </Badge>
  );
}

const STATUS: Record<AnnouncementStatus, { label: string; tone: "neutral" | "upcoming" | "success"; icon: LucideIcon }> = {
  draft: { label: "Draft", tone: "neutral", icon: FilePen },
  scheduled: { label: "Scheduled", tone: "upcoming", icon: CalendarClock },
  published: { label: "Published", tone: "success", icon: CircleCheck },
  archived: { label: "Archived", tone: "neutral", icon: Archive },
};

export function PostStatusBadge({ status }: { status: AnnouncementStatus }) {
  const { label, tone, icon: Icon } = STATUS[status];
  return (
    <Badge tone={tone} data-status={status}>
      <Icon aria-hidden />
      {label}
    </Badge>
  );
}
