"use client";

import dynamic from "next/dynamic";

import { afterPageLoad } from "@/lib/browser/after-load";

import { NineBoxSkeleton } from "./performance-skeletons";

/*
 * The 9-box is dragged and moved, so it runs in the browser. Its code (and
 * Motion's drag features, which only the board loads) arrives once the page
 * itself has loaded, behind a skeleton of the same shape.
 */
const NineBoxView = dynamic(() => afterPageLoad().then(() => import("./ninebox-view")), {
  ssr: false,
  loading: () => <NineBoxSkeleton />,
});

export function NineBoxLoader() {
  return <NineBoxView />;
}
