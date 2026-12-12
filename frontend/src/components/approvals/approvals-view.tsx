"use client";

import { MotionProvider } from "@/components/motion/motion-provider";
import { QueryProvider } from "@/components/providers/query-provider";
import { RoleCheck } from "@/components/session/role-check";

import { Approvals } from "./approvals";

/** The approvals page for the people who approve, with its query cache and the motion for the stamp and the stack. */
export default function ApprovalsView() {
  return (
    <RoleCheck permission="leave.approve" refusal="Approvals are for people who lead a team, HR and admins.">
      <QueryProvider>
        <MotionProvider>
          <Approvals />
        </MotionProvider>
      </QueryProvider>
    </RoleCheck>
  );
}
