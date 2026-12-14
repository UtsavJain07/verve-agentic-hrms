"use client";

import dynamic from "next/dynamic";

import { afterPageLoad } from "@/lib/browser/after-load";

import { UsageSkeleton } from "./usage-skeleton";

/* The card reads and refreshes in the browser, where it also checks the viewer's role; its code arrives once the page itself has loaded. */
const UsageView = dynamic(() => afterPageLoad().then(() => import("./usage-view")), {
  ssr: false,
  loading: () => <UsageSkeleton />,
});

export function UsageLoader() {
  return <UsageView />;
}
