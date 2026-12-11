"use client";

import dynamic from "next/dynamic";

import { afterPageLoad } from "@/lib/browser/after-load";

import { ApprovalsSkeleton } from "./approvals-skeleton";

/*
 * The inbox is live (new requests arrive while it is open) and animated, so
 * it runs in the browser. Its code loads once the page itself has loaded,
 * behind a skeleton of the same shape.
 */
const ApprovalsView = dynamic(() => afterPageLoad().then(() => import("./approvals-view")), {
  ssr: false,
  loading: () => <ApprovalsSkeleton />,
});

export function ApprovalsLoader() {
  return <ApprovalsView />;
}
