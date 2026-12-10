"use client";

import dynamic from "next/dynamic";

import { afterPageLoad } from "@/lib/browser/after-load";

import { OrgSkeleton } from "./org-skeleton";

/*
 * React Flow is the heaviest library in the app, so only this route loads
 * it, and only after the page itself has loaded, behind a skeleton.
 */
const OrgView = dynamic(() => afterPageLoad().then(() => import("./org-view")), {
  ssr: false,
  loading: () => <OrgSkeleton />,
});

export function OrgChart() {
  return <OrgView />;
}
