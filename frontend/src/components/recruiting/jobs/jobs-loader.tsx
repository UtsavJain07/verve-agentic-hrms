"use client";

import dynamic from "next/dynamic";

import { afterPageLoad } from "@/lib/browser/after-load";

import { JobsSkeleton } from "./jobs-skeleton";

/*
 * The jobs list reads the API and is filtered in place, so it runs in the
 * browser. Its code arrives once the page itself has loaded, behind a
 * skeleton of the same shape.
 */
const JobsView = dynamic(() => afterPageLoad().then(() => import("./jobs-view")), {
  ssr: false,
  loading: () => <JobsSkeleton />,
});

export function JobsLoader() {
  return <JobsView />;
}
