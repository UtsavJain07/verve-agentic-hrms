"use client";

import { Suspense } from "react";
import { useParams } from "next/navigation";

import { QueryProvider } from "@/components/providers/query-provider";

import { InterviewDetail } from "./interview-detail";
import { InterviewSkeleton } from "./interview-skeleton";

/** The interview named in the address, with its query cache. Who may see it is the API's call: anyone else gets "not found". */
export default function InterviewView() {
  const { id } = useParams<{ id: string }>();
  return (
    <QueryProvider>
      <Suspense fallback={<InterviewSkeleton />}>
        <InterviewDetail id={id} />
      </Suspense>
    </QueryProvider>
  );
}
