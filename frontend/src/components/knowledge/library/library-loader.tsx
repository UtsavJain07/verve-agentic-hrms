"use client";

import dynamic from "next/dynamic";

import { afterPageLoad } from "@/lib/browser/after-load";

import { LibrarySkeleton } from "./library-skeleton";

/* The library is filtered and uploaded to in the browser; its code arrives once the page itself has loaded, behind a skeleton of the same shape. */
const LibraryView = dynamic(() => afterPageLoad().then(() => import("./library-view")), {
  ssr: false,
  loading: () => <LibrarySkeleton />,
});

export function LibraryLoader() {
  return <LibraryView />;
}
