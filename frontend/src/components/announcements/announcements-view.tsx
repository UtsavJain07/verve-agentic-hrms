"use client";

import { QueryProvider } from "@/components/providers/query-provider";

import { Announcements } from "./announcements";

/** The announcements page with the query cache it reads through. */
export default function AnnouncementsView() {
  return (
    <QueryProvider>
      <Announcements />
    </QueryProvider>
  );
}
