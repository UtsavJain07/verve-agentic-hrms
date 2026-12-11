"use client";

import dynamic from "next/dynamic";

import { afterPageLoad } from "@/lib/browser/after-load";

import { LeaveSkeleton } from "./leave-skeleton";

/*
 * The leave page reacts to what you do (applying, cancelling) and to what
 * others do (a decision arriving), so it runs in the browser. Its code loads
 * once the page itself has loaded, behind a skeleton of the same shape.
 */
const LeaveView = dynamic(() => afterPageLoad().then(() => import("./leave-view")), {
  ssr: false,
  loading: () => <LeaveSkeleton />,
});

export function LeaveLoader() {
  return <LeaveView />;
}
