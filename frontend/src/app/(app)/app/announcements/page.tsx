import { Suspense } from "react";
import type { Metadata } from "next";

import { AnnouncementViews } from "@/components/announcements/announcement-views";
import { AnnouncementsLoader } from "@/components/announcements/announcements-loader";

export const metadata: Metadata = {
  title: "Announcements",
};

type SearchParams = Promise<Record<string, string | string[] | undefined>>;

/**
 * Company news: the pinned post first, then the newest, with reactions. The
 * people who manage posts also write them here, and switch between the feed
 * and their drafts, scheduled and archived posts. The heading is part of the
 * prerendered page; the views tabs wait for the session cookie, and the feed
 * runs in the browser.
 */
export default function AnnouncementsPage({ searchParams }: { searchParams: SearchParams }) {
  return (
    <div className="mx-auto flex max-w-4xl flex-col gap-8">
      <header className="flex flex-col gap-6">
        <div className="flex flex-col gap-3">
          <p className="eyebrow enter-rise">Growth</p>
          <h1 className="text-3xl text-fg">Announcements</h1>
          <p className="max-w-prose text-md text-fg-muted">What is happening across the company, newest first. React to let people know you read it.</p>
        </div>
        <Suspense fallback={null}>
          <AnnouncementViews searchParams={searchParams} />
        </Suspense>
      </header>
      <AnnouncementsLoader />
    </div>
  );
}
