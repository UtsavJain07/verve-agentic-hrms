"use client";

import dynamic from "next/dynamic";

import { afterPageLoad } from "@/lib/browser/after-load";

import { AnnouncementsSkeleton } from "./announcements-skeleton";

/*
 * The feed takes reactions and new posts arrive in it, so it runs in the
 * browser. Its code (with the Markdown renderer) loads once the page itself
 * has loaded, behind a skeleton of the same shape.
 */
const AnnouncementsView = dynamic(() => afterPageLoad().then(() => import("./announcements-view")), {
  ssr: false,
  loading: () => <AnnouncementsSkeleton />,
});

export function AnnouncementsLoader() {
  return <AnnouncementsView />;
}
