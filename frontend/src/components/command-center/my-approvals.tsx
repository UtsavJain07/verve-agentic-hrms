import { Stamp } from "lucide-react";

import { Tile } from "@/components/verve/tile";
import type { ApprovalsPage } from "@/lib/api/types";
import type { Settled } from "@/lib/api/request";
import { subjectOf } from "@/lib/approvals/format";

import { TileFooterLink } from "./tile-footer-link";

/** The oldest requests waiting for the viewer's decision, with the way to the inbox. */
export function MyApprovals({ result }: { result: Settled<ApprovalsPage> }) {
  const items = result.ok ? result.data.items : [];
  const more = result.ok && result.data.next_cursor !== null;
  return (
    <Tile tilt={false} accent={items.length > 0 ? "marigold" : undefined} className="h-full min-h-56" data-testid="my-approvals">
      <div className="flex h-full flex-col gap-4">
        <h3 className="text-lg text-fg">Waiting for you</h3>
        {!result.ok ? (
          <p className="text-md text-fg-muted">This could not be loaded just now.</p>
        ) : items.length === 0 ? (
          <p className="flex items-center gap-2 text-md text-fg-muted">
            <Stamp aria-hidden className="size-4" />
            Nothing to decide. You are all caught up.
          </p>
        ) : (
          <ul className="flex flex-col gap-2.5">
            {items.map((approval) => (
              <li key={approval.id} className="flex flex-col">
                <span className="text-md font-medium text-fg">{approval.requested_by.name}</span>
                <span className="text-sm text-fg-muted">{subjectOf(approval)}</span>
              </li>
            ))}
            {more && <li className="text-sm text-fg-muted">and more in your inbox</li>}
          </ul>
        )}
        <TileFooterLink href="/app/approvals">Open your inbox</TileFooterLink>
      </div>
    </Tile>
  );
}
