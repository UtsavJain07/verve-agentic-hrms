import { Megaphone, Pin } from "lucide-react";

import { ImportantBadge } from "@/components/announcements/post-badges";
import { Tile } from "@/components/verve/tile";
import type { Settled } from "@/lib/api/request";
import { formatPostDay } from "@/lib/announcements/format";
import { tilePosts } from "@/lib/announcements/mappers";
import type { PostView } from "@/lib/announcements/types";
import { excerptOf } from "@/lib/markdown/plain-text";

import { TileFooterLink } from "./tile-footer-link";

interface AnnouncementsTileProps {
  /** The feed's first page (pinned first, then newest), as the server read it. */
  result: Settled<PostView[]>;
  /** The company's time zone, for the days posts went out. */
  timeZone?: string;
}

/**
 * The pinned post and the two latest, drawn on the server with the rest of
 * the Command Center: the browser downloads no code for it. On wide screens
 * the pinned post sits on the left and the latest on the right.
 */
export function AnnouncementsTile({ result, timeZone }: AnnouncementsTileProps) {
  const { pinned, latest } = result.ok ? tilePosts(result.data) : { pinned: null, latest: [] };
  return (
    <Tile tilt={false} data-testid="announcements-tile">
      <section aria-labelledby="announcements-tile-heading" className="flex flex-col gap-4">
        <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
          <h2 id="announcements-tile-heading" className="flex items-center gap-2 text-lg text-fg">
            <Megaphone aria-hidden className="size-4 text-terracotta" />
            Announcements
          </h2>
          <TileFooterLink href="/app/announcements">All announcements</TileFooterLink>
        </div>
        {!result.ok ? (
          <p className="text-md text-fg-muted">This could not be loaded just now.</p>
        ) : pinned === null && latest.length === 0 ? (
          <p className="text-md text-fg-muted">Nothing has been announced yet.</p>
        ) : (
          <div className="grid gap-4 lg:grid-cols-2">
            {pinned && (
              <div className="flex flex-col gap-1.5 rounded-tile border border-terracotta/30 bg-terracotta/6 p-3" data-testid="announcements-tile-pinned">
                <p className="eyebrow flex items-center gap-1.5">
                  <Pin aria-hidden className="size-3.5 text-terracotta" />
                  Pinned
                </p>
                <p className="text-md font-medium break-words text-fg">{pinned.title}</p>
                <p className="line-clamp-2 text-sm text-fg-muted">{excerptOf(pinned.body, 160)}</p>
              </div>
            )}
            {latest.length > 0 && (
              <ul aria-label="Latest posts" className={pinned ? "flex flex-col divide-y divide-grout" : "flex flex-col divide-y divide-grout lg:col-span-2"}>
                {latest.map((post) => (
                  <li key={post.id} className="flex flex-col gap-1 py-2.5 first:pt-0 last:pb-0">
                    <p className="text-md break-words text-fg">{post.title}</p>
                    <p className="flex flex-wrap items-center gap-2 text-sm text-fg-muted">
                      {post.publishedAt && <time dateTime={post.publishedAt}>{formatPostDay(post.publishedAt, timeZone)}</time>}
                      {post.priority === "important" && <ImportantBadge />}
                    </p>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </section>
    </Tile>
  );
}
