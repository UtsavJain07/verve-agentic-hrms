"use client";

import { QueryProvider } from "@/components/providers/query-provider";

import { Leave } from "./leave";

/** The leave page with the query cache it reads through. */
export default function LeaveView() {
  return (
    <QueryProvider>
      <Leave />
    </QueryProvider>
  );
}
