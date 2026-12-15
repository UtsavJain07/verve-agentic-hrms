"use client";

import { Suspense } from "react";
import { NuqsAdapter } from "nuqs/adapters/next/app";

import { TableSkeleton } from "@/components/admin/table-skeleton";
import { QueryProvider } from "@/components/providers/query-provider";

import { RunsList } from "./runs-list";

/** Vera's runs, with what the list needs around it: the query cache and its filters in the URL. */
export default function RunsView() {
  return (
    <QueryProvider>
      <NuqsAdapter>
        <Suspense fallback={<TableSkeleton label="Loading runs" rows={6} />}>
          <RunsList />
        </Suspense>
      </NuqsAdapter>
    </QueryProvider>
  );
}
