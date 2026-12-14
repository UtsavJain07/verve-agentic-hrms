import { formatDateFrom, formatLongDate } from "./dates";
import type { VersionSummaryView } from "./types";

/*
 * Which version of a policy counts. A published version is in force from its
 * effective date until a later one's date comes; one whose date is still to
 * come is scheduled: readable, but not yet what search answers from. The API
 * marks both by its own clock (`inForce`, `scheduled`), so the pages never
 * work them out from the browser's date.
 */

export type VersionRole = "in-force" | "scheduled" | "draft" | "superseded" | "archived";

export interface VersionRoles {
  /** The published version in force today, if any. */
  inForce: VersionSummaryView | null;
  /** Published versions whose date is still to come, the soonest first. */
  scheduled: VersionSummaryView[];
  /** The draft waiting to be published (only the people who manage policies see one). */
  draft: VersionSummaryView | null;
  /** Versions replaced by a later one, the newest first. */
  superseded: VersionSummaryView[];
  archived: VersionSummaryView[];
}

/** Later effective date first; on the same date, the higher number. */
function newestFirst(a: VersionSummaryView, b: VersionSummaryView): number {
  return b.effectiveFrom.localeCompare(a.effectiveFrom) || b.number - a.number;
}

/** What a version is: in force, scheduled, a draft, replaced or archived. */
export function versionRole(version: VersionSummaryView): VersionRole {
  if (version.status === "draft" || version.status === "archived") {
    return version.status;
  }
  if (version.status === "published" && version.inForce) {
    return "in-force";
  }
  if (version.status === "published" && version.scheduled) {
    return "scheduled";
  }
  // Published but neither in force nor to come: a later version's date has passed, before the nightly tidy.
  return "superseded";
}

/** Sorts a policy's versions into their roles. */
export function versionRoles(versions: readonly VersionSummaryView[]): VersionRoles {
  const having = (role: VersionRole) => versions.filter((version) => versionRole(version) === role);
  return {
    inForce: having("in-force")[0] ?? null,
    scheduled: having("scheduled").sort((a, b) => -newestFirst(a, b)),
    draft: having("draft")[0] ?? null,
    superseded: having("superseded").sort(newestFirst),
    archived: having("archived").sort(newestFirst),
  };
}

/** "v2 · in force since 1 April 2026". */
export function inForceText(version: Pick<VersionSummaryView, "number" | "effectiveFrom">): string {
  return `v${version.number} · in force since ${formatLongDate(version.effectiveFrom)}`;
}

/** "Scheduled: v2 from 1 November" (the year is added when it is not this one). */
export function scheduledText(version: Pick<VersionSummaryView, "number" | "effectiveFrom">, today: string): string {
  return `Scheduled: v${version.number} from ${formatDateFrom(version.effectiveFrom, today)}`;
}

/**
 * The version a policy's page opens on: the one asked for, when the viewer
 * may see it; otherwise the one in force, then the next scheduled one, then
 * the draft, then the newest replaced or archived one.
 */
export function versionToShow(versions: readonly VersionSummaryView[], wanted: string | null): VersionSummaryView | null {
  const asked = wanted === null ? undefined : versions.find((version) => version.id === wanted);
  if (asked) {
    return asked;
  }
  const roles = versionRoles(versions);
  return roles.inForce ?? roles.scheduled[0] ?? roles.draft ?? roles.superseded[0] ?? roles.archived[0] ?? null;
}
