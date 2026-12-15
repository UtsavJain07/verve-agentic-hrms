"use client";

import { MotionProvider } from "@/components/motion/motion-provider";
import { QueryProvider } from "@/components/providers/query-provider";

import { Approvals } from "./approvals";

/**
 * The approvals page, with its query cache and the motion for the stamp and
 * the stack. Everyone has an inbox: people who decide find their team's
 * requests in it, and everyone finds the actions Vera prepared for them.
 */
export default function ApprovalsView() {
  return (
    <QueryProvider>
      <MotionProvider>
        <Approvals />
      </MotionProvider>
    </QueryProvider>
  );
}
