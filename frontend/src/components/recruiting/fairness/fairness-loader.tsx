"use client";

import dynamic from "next/dynamic";

import { afterPageLoad } from "@/lib/browser/after-load";

import { FairnessSkeleton } from "./fairness-skeleton";

/*
 * An audit is started and followed in the browser, so its code arrives once
 * the page itself has loaded, behind a skeleton of the same shape.
 */
const FairnessView = dynamic(() => afterPageLoad().then(() => import("./fairness-view")), {
  ssr: false,
  loading: () => <FairnessSkeleton />,
});

export function FairnessLoader() {
  return <FairnessView />;
}
