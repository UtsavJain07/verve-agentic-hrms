import Link from "next/link";
import { Archive, BookOpenText } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { CATEGORY_LABELS, passagesText } from "@/lib/knowledge/labels";
import type { DocumentCardView } from "@/lib/knowledge/types";
import { inForceText } from "@/lib/knowledge/versions";

import { AudienceBadges, CategoryIcon, DraftBadge, ScheduledBadge } from "./badges";

interface DocumentTileProps {
  document: DocumentCardView;
  /** The API's today, "YYYY-MM-DD": a scheduled date in this year is written without its year. */
  today: string;
}

/** "v2 · in force since 1 April 2026", or why no version is. */
function standing(document: DocumentCardView): string {
  if (document.current) {
    return inForceText(document.current);
  }
  if (document.archived) {
    return "No longer in force";
  }
  return document.scheduled ? "Not in force yet" : "Not published yet";
}

/**
 * A policy in the library: its category, its title (a link to the policy),
 * the version in force and since when, who may read it, how many passages
 * search finds it by, a version scheduled to follow, and for the people who
 * manage policies a draft's reading and an archived policy.
 */
export function DocumentTile({ document, today }: DocumentTileProps) {
  const headingId = `policy-${document.id}`;
  const shown = document.current ?? document.scheduled;

  return (
    <article
      aria-labelledby={headingId}
      className="glaze relative flex h-full flex-col gap-4 rounded-card p-4 sm:p-5"
      data-testid="policy-tile"
      data-policy-id={document.id}
    >
      <div className="flex items-start gap-3">
        <CategoryIcon category={document.category} />
        <div className="flex min-w-0 flex-col gap-1">
          <p className="eyebrow">{CATEGORY_LABELS[document.category]}</p>
          <h2 id={headingId} className="text-lg break-words text-fg">
            <Link href={`/app/knowledge/${document.id}`} className="underline-offset-4 after:absolute after:inset-0 after:rounded-card hover:underline">
              {document.title}
            </Link>
          </h2>
        </div>
      </div>

      <p className="text-sm text-fg-muted" data-testid="policy-in-force">
        {standing(document)}
      </p>

      <AudienceBadges audience={document.audience} />

      <div className="mt-auto flex flex-wrap items-center gap-2 border-t border-grout pt-4">
        {shown !== null && (
          <span className="flex items-center gap-1.5 text-sm text-fg-muted tabular-nums">
            <BookOpenText aria-hidden className="size-4" />
            {passagesText(shown.chunkCount)}
          </span>
        )}
        {document.scheduled && <ScheduledBadge version={document.scheduled} today={today} />}
        {document.draft && <DraftBadge status={document.draft.ingestStatus} number={document.draft.number} />}
        {document.archived && (
          <Badge tone="neutral">
            <Archive aria-hidden />
            Archived
          </Badge>
        )}
      </div>
    </article>
  );
}
