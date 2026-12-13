"use client";

import dynamic from "next/dynamic";

import { afterPageLoad } from "@/lib/browser/after-load";

import { ChecklistSkeleton } from "./onboarding-skeletons";

/* The checklist is read and ticked in the browser; its code arrives once the page itself has loaded, behind a skeleton of the same shape. */
const ChecklistView = dynamic(() => afterPageLoad().then(() => import("./checklist-view")), {
  ssr: false,
  loading: () => <ChecklistSkeleton />,
});

export function ChecklistLoader() {
  return <ChecklistView />;
}
