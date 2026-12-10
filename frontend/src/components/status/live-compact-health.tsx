"use client";

import { QueryProvider } from "@/components/providers/query-provider";

import { CompactHealth } from "./compact-health";

/** The overview's health tile with the query cache it polls through. */
export default function LiveCompactHealth() {
  return (
    <QueryProvider>
      <CompactHealth />
    </QueryProvider>
  );
}
