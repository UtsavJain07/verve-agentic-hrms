"use client";

import { Suspense } from "react";

import { QueryProvider } from "@/components/providers/query-provider";

import { InterviewsContent } from "./interviews-content";
import { InterviewsSkeleton } from "./interviews-skeleton";

/** The interviews page's lists, with their query cache. Everyone may see it: panelists are employees. */
export default function InterviewsView() {
  return (
    <QueryProvider>
      <Suspense fallback={<InterviewsSkeleton />}>
        <InterviewsContent />
      </Suspense>
    </QueryProvider>
  );
}
