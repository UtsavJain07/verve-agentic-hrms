"use client";

// React Flow's structural styles; Verve's look is layered on top in org-chart.module.css.
import "@xyflow/react/dist/base.css";

import { ReactFlowProvider } from "@xyflow/react";
import { NuqsAdapter } from "nuqs/adapters/next/app";

import { QueryProvider } from "@/components/providers/query-provider";

import { OrgExplorer } from "./org-explorer";

/** The org chart with what it needs around it: the query cache, URL state and React Flow's store. */
export default function OrgView() {
  return (
    <QueryProvider>
      <NuqsAdapter>
        <ReactFlowProvider>
          <OrgExplorer />
        </ReactFlowProvider>
      </NuqsAdapter>
    </QueryProvider>
  );
}
