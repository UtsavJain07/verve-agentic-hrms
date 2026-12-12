import { announcementViewOf } from "@/lib/announcements/views";
import { getViewer } from "@/lib/server/viewer";
import { can } from "@/lib/session/viewer";

import { AnnouncementViewsNav } from "./announcement-views-nav";

type SearchParams = Promise<Record<string, string | string[] | undefined>>;

/**
 * The views tabs for the people who manage posts, with the one `?view=` asks
 * for marked; nothing for anyone else, who always see the feed. It reads the
 * session cookie and the address, so the page renders it inside a Suspense
 * boundary and the heading above it can still be prerendered.
 */
export async function AnnouncementViews({ searchParams }: { searchParams: SearchParams }) {
  const [viewer, query] = await Promise.all([getViewer(), searchParams]);
  if (viewer === null || !can(viewer, "announcements.manage")) {
    return null;
  }
  return <AnnouncementViewsNav current={announcementViewOf(typeof query.view === "string" ? query.view : null)} />;
}
