import Link from "next/link";
import { BriefcaseBusiness, FilePen, KeyRound, Wallet, type LucideIcon } from "lucide-react";

import { AuditChanges } from "@/components/admin/audit/audit-changes";
import { ChannelBadge } from "@/components/admin/audit/channel-badge";
import { ProblemView } from "@/components/feedback/problem-view";
import { Button } from "@/components/ui/button";
import type { AuditEvent, Employee } from "@/lib/api/types";
import { fieldChanges } from "@/lib/audit/format";
import { firstNameOf } from "@/lib/people/names";
import { profileTabHref } from "@/lib/people/profile-tabs";
import { eventKind, eventTitle, formatCompanyTime, type EventKind } from "@/lib/people/timeline";
import { load, type PageApi } from "@/lib/server/page-api";

import { NotGiven, ProfileCard } from "./fact-list";

const PAGE_SIZE = 20;

const KIND_ICONS: Record<EventKind, LucideIcon> = {
  job: BriefcaseBusiness,
  record: FilePen,
  access: KeyRound,
  pay: Wallet,
};

function TimelineEvent({ event }: { event: AuditEvent }) {
  const Icon = KIND_ICONS[eventKind(event.action)];
  const changes = fieldChanges(event.before ?? null, event.after ?? null);
  return (
    <li className="group relative flex gap-4 pb-6 last:pb-0">
      {/* The rail: a line through every event, with a tile per event on it. */}
      <span aria-hidden className="absolute top-10 bottom-0 left-[1.1875rem] w-px bg-grout-strong group-last:hidden" />
      <span aria-hidden className="relative z-10 grid size-10 shrink-0 place-items-center rounded-tile border border-grout-strong bg-surface-2">
        <Icon className="size-4 text-fg-muted" strokeWidth={1.75} />
      </span>
      <div className="flex min-w-0 flex-1 flex-col gap-1.5 pt-1">
        <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
          <h3 className="text-md font-medium text-fg">{eventTitle(event.action)}</h3>
          <time dateTime={event.at} className="text-sm text-fg-muted">
            {formatCompanyTime(event.at)}
          </time>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-sm text-fg-muted">
          <span>{event.actor ? `By ${event.actor.name}` : "By the system"}</span>
          <ChannelBadge channel={event.channel} />
        </div>
        {changes.length > 0 && (
          <details className="mt-1 rounded-tile border border-grout bg-surface-1">
            <summary className="cursor-pointer px-3 py-2 text-sm text-fg-muted hover:text-fg">
              {changes.length === 1 ? "Show the change" : `Show ${changes.length} changes`}
            </summary>
            <div className="px-1 pb-2">
              <AuditChanges changes={changes} caption={`What “${eventTitle(event.action)}” changed`} />
            </div>
          </details>
        )}
      </div>
    </li>
  );
}

/**
 * Everything recorded about a person, newest first: job changes, record
 * corrections and sign-in activity. The API shows it to the person, HR and
 * admins.
 */
export async function TimelinePanel({ employee, api, cursor }: { employee: Employee; api: PageApi; cursor: string | null }) {
  const firstName = firstNameOf(employee.name, employee.preferred_name);
  const newest = profileTabHref(employee.id, "timeline");
  const result = await load(
    api.GET("/people/{employee_id}/timeline", {
      params: { path: { employee_id: employee.id }, query: { cursor: cursor ?? undefined, limit: PAGE_SIZE } },
    }),
  );
  if (!result.ok) {
    if (result.problem.status === 403) {
      return (
        <ProfileCard title="Timeline">
          <NotGiven>{firstName}&apos;s timeline is for {firstName}, HR and admins.</NotGiven>
        </ProfileCard>
      );
    }
    return (
      <ProblemView
        problem={result.problem}
        headingLevel="h2"
        actions={
          <Button asChild variant="secondary">
            <Link href={newest}>Show the newest events</Link>
          </Button>
        }
      />
    );
  }
  const { items, next_cursor: nextCursor } = result.data;

  return (
    <ProfileCard title="Timeline">
      {items.length === 0 ? (
        <NotGiven>Nothing has been recorded about {firstName} yet.</NotGiven>
      ) : (
        <ol className="flex flex-col">
          {items.map((event) => (
            <TimelineEvent key={event.seq} event={event} />
          ))}
        </ol>
      )}
      {(cursor || nextCursor) && (
        <nav aria-label="Timeline pages" className="flex flex-wrap gap-3 border-t border-grout pt-4">
          {cursor && (
            <Button asChild variant="ghost">
              <Link href={newest} scroll={false}>
                Back to the newest
              </Link>
            </Button>
          )}
          {nextCursor && (
            <Button asChild variant="secondary">
              <Link href={`${newest}&cursor=${encodeURIComponent(nextCursor)}`} scroll={false}>
                Older events
              </Link>
            </Button>
          )}
        </nav>
      )}
    </ProfileCard>
  );
}
