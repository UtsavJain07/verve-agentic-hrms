import Link from "next/link";

import type { VersionSummaryView } from "@/lib/knowledge/types";
import { versionRole, type VersionRole } from "@/lib/knowledge/versions";
import { cn } from "@/lib/utils";

import { VersionRoleBadge } from "../library/badges";

interface VersionChipsProps {
  documentId: string;
  versions: readonly VersionSummaryView[];
  /** The version on screen. */
  shownId: string;
  /** Whether the viewer manages policies, and so sees drafts and replaced versions too. */
  manages: boolean;
}

/** The roles each reader may switch between: everyone the versions that count, managers every one. */
const READER_ROLES: ReadonlySet<VersionRole> = new Set(["in-force", "scheduled"]);

/** Newest first: a draft, the scheduled ones, the one in force, then the replaced and archived ones. */
const ROLE_ORDER: readonly VersionRole[] = ["draft", "scheduled", "in-force", "superseded", "archived"];

/**
 * The policy's versions as chips, each a link to that version: the one in
 * force and any scheduled to follow, and for the people who manage policies
 * the draft and the replaced versions as well. The version on screen is
 * marked as current.
 */
export function VersionChips({ documentId, versions, shownId, manages }: VersionChipsProps) {
  const chips = versions
    .map((version) => ({ version, role: versionRole(version) }))
    .filter(({ version, role }) => manages || READER_ROLES.has(role) || version.id === shownId)
    .sort((a, b) => ROLE_ORDER.indexOf(a.role) - ROLE_ORDER.indexOf(b.role) || b.version.number - a.version.number);
  if (chips.length < 2) {
    return null;
  }
  return (
    <nav aria-label="Versions">
      <ul className="flex flex-wrap gap-2" data-testid="version-chips">
        {chips.map(({ version, role }) => {
          const current = version.id === shownId;
          return (
            <li key={version.id}>
              <Link
                href={`/app/knowledge/${documentId}?version=${version.id}`}
                aria-current={current ? "page" : undefined}
                className={cn("block rounded-chip", current ? "ring-2 ring-terracotta ring-offset-2 ring-offset-bg" : "hover:ring-1 hover:ring-grout-strong")}
              >
                <VersionRoleBadge version={version} role={role} />
              </Link>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
