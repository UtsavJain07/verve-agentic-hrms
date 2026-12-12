/*
 * The announcements page's views: the feed for everyone, and for the people
 * who manage posts the drafts, scheduled and archived lists. Each view is its
 * own address (`?view=`), so it can be linked to and comes back on reload.
 */

export const ANNOUNCEMENT_VIEWS = [
  { id: "feed", label: "Feed" },
  { id: "drafts", label: "Drafts" },
  { id: "scheduled", label: "Scheduled" },
  { id: "archived", label: "Archived" },
] as const;

export type AnnouncementView = (typeof ANNOUNCEMENT_VIEWS)[number]["id"];

/** The view a `?view=` value asks for; anything unknown is the feed. */
export function announcementViewOf(value: string | null | undefined): AnnouncementView {
  return ANNOUNCEMENT_VIEWS.find((view) => view.id === value)?.id ?? "feed";
}

export function announcementViewHref(view: AnnouncementView): string {
  return view === "feed" ? "/app/announcements" : `/app/announcements?view=${view}`;
}
