"use client";

import { Suspense } from "react";
import { NuqsAdapter } from "nuqs/adapters/next/app";

import { QueryProvider } from "@/components/providers/query-provider";

import { TableSkeleton } from "../table-skeleton";
import { UsersBrowser } from "./users-browser";

/** The user list with what it needs around it: the query cache and the URL-state adapter. */
export default function UsersView() {
  return (
    <QueryProvider>
      <NuqsAdapter>
        <Suspense fallback={<TableSkeleton label="Loading users" />}>
          <UsersBrowser />
        </Suspense>
      </NuqsAdapter>
    </QueryProvider>
  );
}
