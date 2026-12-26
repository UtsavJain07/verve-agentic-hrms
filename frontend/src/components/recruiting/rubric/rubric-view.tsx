"use client";

import { QueryProvider } from "@/components/providers/query-provider";
import { RoleCheck } from "@/components/session/role-check";

import { RubricPanel } from "./rubric-panel";

/** A job's rubric for the people who hire, with the query cache it reads through. */
export default function RubricView() {
  return (
    <RoleCheck permission="recruiting.read" refusal="Screening rubrics are for HR, admins and the job's hiring manager.">
      <QueryProvider>
        <RubricPanel />
      </QueryProvider>
    </RoleCheck>
  );
}
