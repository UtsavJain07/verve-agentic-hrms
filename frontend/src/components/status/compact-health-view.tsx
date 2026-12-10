"use client";

import dynamic from "next/dynamic";

import { CompactHealthCard } from "./compact-health-card";

/*
 * The overview's health tile loads after the page around it, so the polling
 * query cache and the typed API client stay out of the page's first download.
 * Meanwhile the tile shows its "checking" state, which is exactly how the
 * live one starts, so nothing changes size when it takes over.
 */
export const CompactHealthView = dynamic(() => import("./live-compact-health"), {
  ssr: false,
  loading: () => <CompactHealthCard state="checking" components={null} />,
});
