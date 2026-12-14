import type { ReactNode } from "react";
import { CircleX } from "lucide-react";

import { formatLongDate } from "@/lib/knowledge/dates";
import { CATEGORY_LABELS } from "@/lib/knowledge/labels";
import type { DocumentView, VersionView } from "@/lib/knowledge/types";
import { isEveryone } from "@/lib/knowledge/audience";
import { versionRole } from "@/lib/knowledge/versions";

import { AudienceBadges, CategoryIcon, VersionRoleBadge } from "../library/badges";
import { VersionChips } from "./version-chips";

interface ViewerHeaderProps {
  document: DocumentView;
  version: VersionView;
  manages: boolean;
  /** The buttons under the facts: download, ask, and the managers' own. */
  actions?: ReactNode;
}

function Fact({ term, children }: { term: string; children: ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col gap-1">
      <dt className="text-xs text-fg-muted">{term}</dt>
      <dd className="text-md text-fg">{children}</dd>
    </div>
  );
}

/**
 * The top of a policy's page: its title as the page's heading, the versions
 * to switch between, the version's standing and date, who may read it, who
 * owns it, what changed, and why it could not be read when it failed.
 */
export function ViewerHeader({ document, version, manages, actions }: ViewerHeaderProps) {
  const role = versionRole(version);
  return (
    <header className="flex flex-col gap-5" data-testid="viewer-header">
      <div className="flex items-start gap-4">
        <CategoryIcon category={document.category} className="size-12" />
        <div className="flex min-w-0 flex-col gap-1">
          <p className="eyebrow">{CATEGORY_LABELS[document.category]}</p>
          <h1 className="text-3xl break-words text-fg">{version.title}</h1>
        </div>
      </div>

      <VersionChips documentId={document.id} versions={document.versions} shownId={version.id} manages={manages} />

      <dl className="grid gap-x-6 gap-y-4 sm:grid-cols-2 lg:grid-cols-4">
        <Fact term="This version">
          <VersionRoleBadge version={version} role={role} />
        </Fact>
        <Fact term={role === "scheduled" || role === "draft" ? "In force from" : "In force since"}>{formatLongDate(version.effectiveFrom)}</Fact>
        <Fact term="Who may read it">{isEveryone(document.audience) ? "Everyone" : <AudienceBadges audience={document.audience} />}</Fact>
        <Fact term="Owner">{document.owner?.name ?? "Not named"}</Fact>
      </dl>

      {version.changeNote && (
        <p className="max-w-3xl text-md text-fg-muted">
          <span className="text-fg">What changed:</span> {version.changeNote}
        </p>
      )}

      {version.ingestStatus === "failed" && (
        <div className="flex items-start gap-2.5 rounded-tile border border-vermilion/45 bg-vermilion/10 px-4 py-3" data-testid="version-failed">
          <CircleX aria-hidden className="mt-0.5 size-4 shrink-0 text-vermilion" />
          <p className="text-md text-fg">
            <span className="font-medium">This version could not be read.</span> {version.ingestError ?? "The file could not be turned into text."}{" "}
            {manages && "Discard it and upload the file again, or a readable copy of it."}
          </p>
        </div>
      )}

      {actions}
    </header>
  );
}
