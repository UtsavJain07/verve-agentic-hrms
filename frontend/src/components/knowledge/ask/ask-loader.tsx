"use client";

import dynamic from "next/dynamic";

import { afterPageLoad } from "@/lib/browser/after-load";

import { AskSkeleton } from "./ask-skeleton";

/* Questions are asked in the browser; the conversation's code arrives once the page itself has loaded, behind a skeleton of the same shape. */
const AskView = dynamic(() => afterPageLoad().then(() => import("./ask-view")), {
  ssr: false,
  loading: () => <AskSkeleton />,
});

export function AskLoader() {
  return <AskView />;
}
