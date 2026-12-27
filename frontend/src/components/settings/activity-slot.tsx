"use client";

import dynamic from "next/dynamic";

import { Skeleton } from "@/components/ui/skeleton";
import { afterPageLoad } from "@/lib/browser/after-load";

/* The activity feed polls the API, so it runs in the browser; its code loads once the page has. */
const ActivityFeed = dynamic(() => afterPageLoad().then(() => import("./activity-feed")), {
  ssr: false,
  loading: () => <Skeleton className="h-40" />,
});

export function ActivitySlot() {
  return <ActivityFeed />;
}
