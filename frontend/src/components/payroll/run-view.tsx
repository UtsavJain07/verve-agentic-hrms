"use client";

import { Suspense } from "react";
import { useParams } from "next/navigation";

import { MotionProvider } from "@/components/motion/motion-provider";
import { QueryProvider } from "@/components/providers/query-provider";
import { RoleCheck } from "@/components/session/role-check";

import { Run } from "./run";
import { RunSkeleton } from "./run-skeleton";

/** The run named in the address, for HR, with its query cache and the motion for the stepper and the charts. */
export default function RunView() {
  const { id } = useParams<{ id: string }>();
  return (
    <RoleCheck permission="payroll.run" refusal="Payroll is run by HR.">
      <QueryProvider>
        <MotionProvider>
          <Suspense fallback={<RunSkeleton />}>
            <Run id={id} />
          </Suspense>
        </MotionProvider>
      </QueryProvider>
    </RoleCheck>
  );
}
