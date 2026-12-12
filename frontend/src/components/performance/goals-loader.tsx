"use client";

import dynamic from "next/dynamic";

import { afterPageLoad } from "@/lib/browser/after-load";

import { GoalsSkeleton } from "./performance-skeletons";

/*
 * Goals change as people check in, so the page runs in the browser. Its code
 * loads once the page itself has loaded, behind a skeleton of the same shape.
 */
const GoalsView = dynamic(() => afterPageLoad().then(() => import("./goals-view")), {
  ssr: false,
  loading: () => <GoalsSkeleton />,
});

export function GoalsLoader() {
  return <GoalsView />;
}
