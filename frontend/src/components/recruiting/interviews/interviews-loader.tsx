"use client";

import dynamic from "next/dynamic";

import { afterPageLoad } from "@/lib/browser/after-load";

import { InterviewsSkeleton } from "./interviews-skeleton";

/* The lists load once the page itself has loaded, behind a skeleton of the same shape. */
const InterviewsView = dynamic(() => afterPageLoad().then(() => import("./interviews-view")), {
  ssr: false,
  loading: () => <InterviewsSkeleton />,
});

export function InterviewsLoader() {
  return <InterviewsView />;
}
