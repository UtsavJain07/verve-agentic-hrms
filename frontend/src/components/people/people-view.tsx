"use client";

import { Suspense } from "react";
import { NuqsAdapter } from "nuqs/adapters/next/app";

import { QueryProvider } from "@/components/providers/query-provider";

import { Directory } from "./directory";
import { DirectorySkeleton } from "./directory-skeleton";

/** The directory with what it needs around it: the query cache and the URL-state adapter. */
export default function PeopleView() {
  return (
    <QueryProvider>
      <NuqsAdapter>
        <Suspense fallback={<DirectorySkeleton />}>
          <Directory />
        </Suspense>
      </NuqsAdapter>
    </QueryProvider>
  );
}
