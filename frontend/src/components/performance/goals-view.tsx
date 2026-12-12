"use client";

import { QueryProvider } from "@/components/providers/query-provider";

import { Goals } from "./goals";

/** The goals page with the query cache it reads through. */
export default function GoalsView() {
  return (
    <QueryProvider>
      <Goals />
    </QueryProvider>
  );
}
