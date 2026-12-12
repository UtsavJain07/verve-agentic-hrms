"use client";

import { MotionProvider } from "@/components/motion/motion-provider";
import { QueryProvider } from "@/components/providers/query-provider";
import { RoleCheck } from "@/components/session/role-check";

import { Runs } from "./runs";

/** The runs page for HR, with its query cache and the motion for the steppers. */
export default function PayrollView() {
  return (
    <RoleCheck permission="payroll.run" refusal="Payroll is run by HR.">
      <QueryProvider>
        <MotionProvider>
          <Runs />
        </MotionProvider>
      </QueryProvider>
    </RoleCheck>
  );
}
