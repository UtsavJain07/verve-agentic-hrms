"use client";

import { QueryProvider } from "@/components/providers/query-provider";
import { RoleCheck } from "@/components/session/role-check";

import { Jobs } from "./jobs";

/** The jobs list for the people who hire, with the query cache it reads through. */
export default function JobsView() {
  return (
    <RoleCheck permission="recruiting.read" refusal="Recruiting is for HR, admins and hiring managers.">
      <QueryProvider>
        <Jobs />
      </QueryProvider>
    </RoleCheck>
  );
}
