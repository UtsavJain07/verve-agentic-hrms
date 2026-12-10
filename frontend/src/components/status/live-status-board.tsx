"use client";

import { MotionProvider } from "@/components/motion/motion-provider";
import { QueryProvider } from "@/components/providers/query-provider";

import { StatusBoard } from "./status-board";

/** The status board with what it needs around it: the query cache that polls, and Motion for its tiles. */
export default function LiveStatusBoard({ webVersion }: { webVersion: string }) {
  return (
    <QueryProvider>
      <MotionProvider>
        <StatusBoard webVersion={webVersion} />
      </MotionProvider>
    </QueryProvider>
  );
}
