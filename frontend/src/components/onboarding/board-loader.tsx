"use client";

import dynamic from "next/dynamic";

import { afterPageLoad } from "@/lib/browser/after-load";

import { BoardSkeleton } from "./onboarding-skeletons";

/* The board reads and filters in the browser; its code arrives once the page itself has loaded, behind a skeleton of the same shape. */
const BoardView = dynamic(() => afterPageLoad().then(() => import("./board-view")), {
  ssr: false,
  loading: () => <BoardSkeleton />,
});

export function BoardLoader() {
  return <BoardView />;
}
