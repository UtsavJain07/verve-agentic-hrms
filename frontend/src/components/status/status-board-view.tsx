"use client";

import dynamic from "next/dynamic";

import { StatusBoardSkeleton } from "./status-skeletons";

/*
 * The status board loads after the page around it. What it needs (the polling
 * query cache, the typed API client, Motion for the tiles) stays out of the
 * page's first download, so the page paints and responds sooner; a skeleton
 * of the same shape holds its place meanwhile. It renders only in the
 * browser: the server has no live data to show.
 */
export const StatusBoardView = dynamic(() => import("./live-status-board"), {
  ssr: false,
  loading: () => <StatusBoardSkeleton />,
});
