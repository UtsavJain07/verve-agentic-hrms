"use client";

import dynamic from "next/dynamic";

import { afterPageLoad } from "@/lib/browser/after-load";

import { TableSkeleton } from "../table-skeleton";

/*
 * Everything on the audit page reacts to clicks (filters in the URL, rows
 * that open, the tamper check), so it runs in the browser. Its code loads
 * once the page itself has loaded, behind a skeleton of the same shape.
 */
const AuditView = dynamic(() => afterPageLoad().then(() => import("./audit-view")), {
  ssr: false,
  loading: () => <TableSkeleton label="Loading the audit log" />,
});

export function AuditLog() {
  return <AuditView />;
}
