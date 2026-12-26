"use client";

import dynamic from "next/dynamic";

import { afterPageLoad } from "@/lib/browser/after-load";

import { RubricSkeleton } from "./rubric-skeleton";

/*
 * The rubric is edited in the browser (the form, the weight sliders), so its
 * code arrives once the page itself has loaded, behind a skeleton of the same
 * shape.
 */
const RubricView = dynamic(() => afterPageLoad().then(() => import("./rubric-view")), {
  ssr: false,
  loading: () => <RubricSkeleton />,
});

export function RubricLoader() {
  return <RubricView />;
}
