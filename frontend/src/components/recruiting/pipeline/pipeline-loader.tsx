"use client";

import dynamic from "next/dynamic";

import { afterPageLoad } from "@/lib/browser/after-load";

import { PipelineSkeleton } from "./pipeline-skeleton";

/*
 * A job's board is dragged and moved, so it runs in the browser. Its code
 * (and Motion's drag features, which only the board loads) arrives once the
 * page itself has loaded, behind a skeleton of the same shape.
 */
const PipelineView = dynamic(() => afterPageLoad().then(() => import("./pipeline-view")), {
  ssr: false,
  loading: () => <PipelineSkeleton />,
});

export function PipelineLoader() {
  return <PipelineView />;
}
