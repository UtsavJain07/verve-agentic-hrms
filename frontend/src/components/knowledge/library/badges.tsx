import type { ComponentType, SVGProps } from "react";
import {
  Archive,
  Banknote,
  Building,
  CalendarClock,
  CircleCheck,
  CircleX,
  Clock,
  Coins,
  DoorOpen,
  FileClock,
  FilePen,
  FileText,
  HeartHandshake,
  House,
  LoaderCircle,
  Lock,
  Plane,
  Scale,
  ShieldCheck,
  Siren,
  TreePalm,
  UsersRound,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { audienceBadges } from "@/lib/knowledge/audience";
import { formatDateFrom, formatLongDate } from "@/lib/knowledge/dates";
import { draftState } from "@/lib/knowledge/labels";
import type { AudienceView, DocumentCategory, IngestStatus, VersionSummaryView } from "@/lib/knowledge/types";
import type { VersionRole } from "@/lib/knowledge/versions";
import { cn } from "@/lib/utils";

type Icon = ComponentType<SVGProps<SVGSVGElement>>;

const CATEGORY_ICONS: Record<DocumentCategory, Icon> = {
  leave: TreePalm,
  attendance: Clock,
  remote_work: House,
  travel_expense: Plane,
  conduct: Scale,
  benefits: HeartHandshake,
  payroll: Banknote,
  it_security: ShieldCheck,
  on_call: Siren,
  management: UsersRound,
  compensation: Coins,
  office: Building,
  onboarding: DoorOpen,
  general: FileText,
};

/** A category's icon on a small glazed tile. Decorative: the category's name is always written beside it. */
export function CategoryIcon({ category, className }: { category: DocumentCategory; className?: string }) {
  const Icon = CATEGORY_ICONS[category];
  return (
    <span aria-hidden className={cn("grid size-10 shrink-0 place-items-center rounded-tile border border-grout-strong bg-surface-3 text-terracotta", className)}>
      <Icon className="size-5" />
    </span>
  );
}

/** One locked badge per limit on who may read a policy; nothing for a policy everyone may read. */
export function AudienceBadges({ audience, className }: { audience: AudienceView; className?: string }) {
  const badges = audienceBadges(audience);
  if (badges.length === 0) {
    return null;
  }
  return (
    <ul aria-label="Who may read it" className={cn("flex flex-wrap gap-1.5", className)}>
      {badges.map((badge) => (
        <li key={badge.key}>
          <Badge tone="neutral" data-audience={badge.kind}>
            <Lock aria-hidden />
            {badge.label}
          </Badge>
        </li>
      ))}
    </ul>
  );
}

/** A draft's reading, for the managers who see drafts: "Reading…", "Ready to publish" or "Failed". */
export function DraftBadge({ status, number }: { status: IngestStatus; number: number }) {
  const { label, tone } = draftState(status);
  const Icon = status === "indexed" ? CircleCheck : status === "failed" ? CircleX : LoaderCircle;
  return (
    <Badge tone={tone} data-testid="draft-badge">
      <Icon aria-hidden className={cn(status !== "indexed" && status !== "failed" && "animate-spin motion-reduce:animate-none")} />
      Draft v{number}: {label}
    </Badge>
  );
}

/** "Scheduled: v2 from 1 November". */
export function ScheduledBadge({ version, today }: { version: Pick<VersionSummaryView, "number" | "effectiveFrom">; today: string }) {
  return (
    <Badge tone="upcoming" data-testid="scheduled-badge">
      <CalendarClock aria-hidden />
      Scheduled: v{version.number} from {formatDateFrom(version.effectiveFrom, today)}
    </Badge>
  );
}

const ROLE_WORDS: Record<VersionRole, { label: string; tone: "success" | "upcoming" | "brand" | "neutral"; icon: Icon }> = {
  "in-force": { label: "In force", tone: "success", icon: CircleCheck },
  scheduled: { label: "Scheduled", tone: "upcoming", icon: CalendarClock },
  draft: { label: "Draft", tone: "brand", icon: FilePen },
  superseded: { label: "Superseded", tone: "neutral", icon: FileClock },
  archived: { label: "Archived", tone: "neutral", icon: Archive },
};

/** What a version is, in a word: "In force", "Scheduled", "Draft", "Superseded" or "Archived". */
export function versionRoleLabel(role: VersionRole): string {
  return ROLE_WORDS[role].label;
}

/** A version's number and role, with its date: "v2 · In force · 1 April 2026". */
export function VersionRoleBadge({ version, role, className }: { version: VersionSummaryView; role: VersionRole; className?: string }) {
  const { label, tone, icon: Icon } = ROLE_WORDS[role];
  return (
    <Badge tone={tone} className={className} data-role={role}>
      <Icon aria-hidden />v{version.number} · {label}
      <span className="font-normal text-fg-muted">· {formatLongDate(version.effectiveFrom)}</span>
    </Badge>
  );
}
