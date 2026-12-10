"use client";

import { Suspense } from "react";
import { NuqsAdapter } from "nuqs/adapters/next/app";

import { MotionProvider } from "@/components/motion/motion-provider";
import { QueryProvider } from "@/components/providers/query-provider";

import { TableSkeleton } from "../table-skeleton";
import { AuditBrowser } from "./audit-browser";
import { VerifyChain } from "./verify-chain";

/** The audit log with what it needs around it: the query cache, URL state and, for the tamper check, Motion. */
export default function AuditView() {
  return (
    <QueryProvider>
      <div className="flex flex-col gap-8">
        <MotionProvider>
          <VerifyChain />
        </MotionProvider>
        <NuqsAdapter>
          <Suspense fallback={<TableSkeleton label="Loading the audit log" />}>
            <AuditBrowser />
          </Suspense>
        </NuqsAdapter>
      </div>
    </QueryProvider>
  );
}
