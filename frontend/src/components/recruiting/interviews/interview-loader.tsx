"use client";

import dynamic from "next/dynamic";

import { afterPageLoad } from "@/lib/browser/after-load";

import { InterviewSkeleton } from "./interview-skeleton";

/* The interview, its scorecard form and the scorecards load once the page itself has loaded, behind a skeleton of the same shape. */
const InterviewView = dynamic(() => afterPageLoad().then(() => import("./interview-view")), {
  ssr: false,
  loading: () => <InterviewSkeleton />,
});

export function InterviewLoader() {
  return <InterviewView />;
}
