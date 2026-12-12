import Link from "next/link";

import { ANNOUNCEMENT_VIEWS, announcementViewHref, type AnnouncementView } from "@/lib/announcements/views";
import { cn } from "@/lib/utils";

/**
 * For the people who manage posts: the feed and the posts not in it (drafts,
 * scheduled and archived ones), as links styled as tabs. It is rendered on
 * the server, like the performance tabs, so its links add no code of their
 * own to the page.
 */
export function AnnouncementViewsNav({ current }: { current: AnnouncementView }) {
  return (
    <nav aria-label="Announcement views" className="-mb-px overflow-x-auto border-b border-grout">
      <ul className="flex gap-1">
        {ANNOUNCEMENT_VIEWS.map((view) => {
          const active = view.id === current;
          return (
            <li key={view.id}>
              <Link
                href={announcementViewHref(view.id)}
                scroll={false}
                aria-current={active ? "page" : undefined}
                className={cn(
                  "relative flex h-11 items-center px-4 text-md whitespace-nowrap text-fg-muted transition-colors duration-hover hover:text-fg",
                  active && "text-fg after:absolute after:inset-x-3 after:-bottom-px after:h-0.5 after:rounded-full after:bg-terracotta",
                )}
              >
                {view.label}
              </Link>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
