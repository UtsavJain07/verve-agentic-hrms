"use client";

import { useState } from "react";
import Link from "next/link";
import { ChevronDown } from "lucide-react";

import type { AuditEvent } from "@/lib/api/types";
import { entityLabel, fieldChanges, formatEventTime, profileHref } from "@/lib/audit/format";
import { cn } from "@/lib/utils";

import { AuditChanges } from "./audit-changes";
import { ChannelBadge } from "./channel-badge";

/** The columns of the events table, so the expanded row can span them all. */
export const AUDIT_COLUMNS = 6;

const CELL = "border-b border-grout px-3 py-3 align-middle";

/** One event: when, who, from where, what, about what, and a button that opens what changed. */
export function AuditRow({ event }: { event: AuditEvent }) {
  const [open, setOpen] = useState(false);
  const changes = fieldChanges(event.before, event.after);
  const detailsId = `audit-event-${event.seq}`;
  const href = profileHref(event);
  const shortId = event.entity_id?.slice(0, 8);

  return (
    <>
      <tr className={cn("transition-colors duration-hover hover:bg-surface-2", open && "bg-surface-2")}>
        <td className={cn(CELL, "whitespace-nowrap")}>
          <time dateTime={event.at} className="block text-fg">
            {formatEventTime(event.at)}
          </time>
          <span className="font-mono text-xs text-fg-muted">#{event.seq}</span>
        </td>
        <td className={CELL}>{event.actor ? event.actor.name : <span className="text-fg-muted">System</span>}</td>
        <td className={CELL}>
          <ChannelBadge channel={event.channel} />
        </td>
        <td className={CELL}>
          <code className="font-mono text-sm text-fg">{event.action}</code>
        </td>
        <td className={CELL}>
          <span className="block text-fg">{entityLabel(event.entity_type)}</span>
          {shortId &&
            (href ? (
              <Link href={href} title={event.entity_id ?? undefined} className="font-mono text-xs text-terracotta underline decoration-terracotta/40 underline-offset-4 hover:decoration-terracotta">
                {shortId}
                <span className="sr-only">: open this person&apos;s profile</span>
              </Link>
            ) : (
              <span title={event.entity_id ?? undefined} className="font-mono text-xs text-fg-muted">
                {shortId}
              </span>
            ))}
        </td>
        <td className={cn(CELL, "text-right whitespace-nowrap")}>
          {changes.length > 0 ? (
            <button
              type="button"
              aria-expanded={open}
              // Only point at the details while they exist.
              aria-controls={open ? detailsId : undefined}
              onClick={() => setOpen(!open)}
              className="inline-flex cursor-pointer items-center gap-1.5 rounded-[6px] px-2 py-1 text-sm text-fg-muted transition-colors duration-hover hover:bg-surface-3 hover:text-fg"
            >
              {open ? "Hide" : "Show"} {changes.length} {changes.length === 1 ? "field" : "fields"}{" "}
              {/* The space stays outside: screen readers drop leading spaces inside an element. */}
              <span className="sr-only">
                of event {event.seq}, {event.action}
              </span>
              <ChevronDown
                aria-hidden
                className={cn("size-4 transition-transform duration-ui motion-reduce:transition-none", open && "rotate-180")}
              />
            </button>
          ) : (
            <span className="text-sm text-fg-muted">No fields</span>
          )}
        </td>
      </tr>
      {open && (
        <tr id={detailsId}>
          <td colSpan={AUDIT_COLUMNS} className="border-b border-grout bg-surface-1 px-3 py-3">
            <AuditChanges changes={changes} caption={`What event ${event.seq} (${event.action}) recorded`} />
          </td>
        </tr>
      )}
    </>
  );
}
