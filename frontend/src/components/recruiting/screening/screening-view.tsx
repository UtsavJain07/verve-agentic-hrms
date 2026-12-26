"use client";

import { QueryProvider } from "@/components/providers/query-provider";
import { RoleCheck } from "@/components/session/role-check";

import { ScreeningPanel } from "./screening-panel";

/** A job's AI screening for the people who hire, with the query cache it reads through. */
export default function ScreeningView() {
  return (
    <RoleCheck permission="recruiting.read" refusal="AI screening is for HR, admins and the job's hiring manager.">
      <QueryProvider>
        <ScreeningPanel />
      </QueryProvider>
    </RoleCheck>
  );
}
