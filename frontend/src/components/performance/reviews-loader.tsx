"use client";

import dynamic from "next/dynamic";

import { afterPageLoad } from "@/lib/browser/after-load";

import { ReviewsSkeleton } from "./performance-skeletons";

/*
 * Reviews move on as people submit them, so the page runs in the browser.
 * Its code loads once the page itself has loaded, behind a skeleton of the
 * same shape.
 */
const ReviewsView = dynamic(() => afterPageLoad().then(() => import("./reviews-view")), {
  ssr: false,
  loading: () => <ReviewsSkeleton />,
});

export function ReviewsLoader() {
  return <ReviewsView />;
}
