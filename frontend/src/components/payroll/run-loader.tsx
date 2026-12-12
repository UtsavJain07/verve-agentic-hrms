"use client";

import dynamic from "next/dynamic";

import { afterPageLoad } from "@/lib/browser/after-load";

import { RunSkeleton } from "./run-skeleton";

/*
 * A run is live while it computes, and its charts draw in, so it runs in the
 * browser. Its code loads once the page itself has loaded, behind a skeleton
 * of the same shape.
 */
const RunView = dynamic(() => afterPageLoad().then(() => import("./run-view")), {
  ssr: false,
  loading: () => <RunSkeleton />,
});

export function RunLoader() {
  return <RunView />;
}
