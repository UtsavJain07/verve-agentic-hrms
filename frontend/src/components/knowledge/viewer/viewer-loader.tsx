"use client";

import dynamic from "next/dynamic";

import { afterPageLoad } from "@/lib/browser/after-load";

import { ViewerSkeleton } from "./viewer-skeleton";

/*
 * A policy's text, its passages and the cited span are laid out in the
 * browser; their code arrives once the page itself has loaded, behind a
 * skeleton of the same shape.
 */
const ViewerView = dynamic(() => afterPageLoad().then(() => import("./viewer-view")), {
  ssr: false,
  loading: () => <ViewerSkeleton />,
});

export function ViewerLoader() {
  return <ViewerView />;
}
