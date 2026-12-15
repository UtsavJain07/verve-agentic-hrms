"use client";

import dynamic from "next/dynamic";

import { TableSkeleton } from "@/components/admin/table-skeleton";
import { afterPageLoad } from "@/lib/browser/after-load";

/*
 * The runs list reacts to clicks (filters in the URL, more runs on request),
 * so it runs in the browser. Its code loads once the page itself has loaded,
 * behind a skeleton of the same shape.
 */
const RunsView = dynamic(() => afterPageLoad().then(() => import("./runs-view")), {
  ssr: false,
  loading: () => <TableSkeleton label="Loading runs" rows={6} />,
});

export function RunsLoader() {
  return <RunsView />;
}
