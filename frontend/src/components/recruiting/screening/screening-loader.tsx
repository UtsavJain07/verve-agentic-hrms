"use client";

import dynamic from "next/dynamic";

import { afterPageLoad } from "@/lib/browser/after-load";

import { ScreeningSkeleton } from "./screening-skeleton";

/*
 * Screening is started, followed and re-ranked in the browser, so its code
 * arrives once the page itself has loaded, behind a skeleton of the same
 * shape.
 */
const ScreeningView = dynamic(() => afterPageLoad().then(() => import("./screening-view")), {
  ssr: false,
  loading: () => <ScreeningSkeleton />,
});

export function ScreeningLoader() {
  return <ScreeningView />;
}
