"use client";

import dynamic from "next/dynamic";

import { afterPageLoad } from "@/lib/browser/after-load";

import { TableSkeleton } from "../table-skeleton";

/* Every control on this page acts at once, so it runs in the browser; its code loads after the page itself. */
const UsersView = dynamic(() => afterPageLoad().then(() => import("./users-view")), {
  ssr: false,
  loading: () => <TableSkeleton label="Loading users" />,
});

export function UsersAdmin() {
  return <UsersView />;
}
