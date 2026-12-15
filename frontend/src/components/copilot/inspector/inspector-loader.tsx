"use client";

import dynamic from "next/dynamic";

import { afterPageLoad } from "@/lib/browser/after-load";

import { InspectorSkeleton } from "./inspector-skeleton";

/*
 * The Inspector follows a live run and draws its graph with React Flow, the
 * heaviest library in the app, so its code loads once the page itself has
 * loaded, behind a skeleton of the same shape; React Flow comes later still,
 * in a chunk of its own.
 */
const InspectorView = dynamic(() => afterPageLoad().then(() => import("./inspector-view")), {
  ssr: false,
  loading: () => <InspectorSkeleton />,
});

export function InspectorLoader() {
  return <InspectorView />;
}
