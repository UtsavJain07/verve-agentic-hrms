"use client";

import { useReadiness } from "@/lib/system/queries";
import { deriveComponents, deriveOverallState } from "@/lib/system/status";

import { CompactHealthCard } from "./compact-health-card";

/**
 * A small live summary of system health for the overview page. It shares the
 * status page's query, so moving between the two shows cached data at once.
 */
export function CompactHealth() {
  const { data } = useReadiness();
  return <CompactHealthCard state={deriveOverallState(data)} components={data ? deriveComponents(data) : null} />;
}
