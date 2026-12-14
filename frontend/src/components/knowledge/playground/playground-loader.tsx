"use client";

import dynamic from "next/dynamic";

import { afterPageLoad } from "@/lib/browser/after-load";

import { PlaygroundSkeleton } from "./playground-skeleton";

/* The playground searches from the browser, where it also checks the viewer's role; its code arrives once the page itself has loaded. */
const PlaygroundView = dynamic(() => afterPageLoad().then(() => import("./playground-view")), {
  ssr: false,
  loading: () => <PlaygroundSkeleton />,
});

export function PlaygroundLoader() {
  return <PlaygroundView />;
}
