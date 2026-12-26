"use client";

import dynamic from "next/dynamic";

import { afterPageLoad } from "@/lib/browser/after-load";

import { AskSkeleton } from "./ask-skeleton";

/*
 * Questions are asked in the browser; the question box's code arrives once
 * the page itself has loaded, behind an outline of the same shape. The
 * answer's code, with the charts', is a second chunk that loads on asking.
 */
const AskView = dynamic(() => afterPageLoad().then(() => import("./ask-view")), {
  ssr: false,
  loading: () => <AskSkeleton />,
});

export function AskLoader() {
  return <AskView />;
}
