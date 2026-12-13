"use client";

import { QueryProvider } from "@/components/providers/query-provider";
import { RoleCheck } from "@/components/session/role-check";

import { JobPipeline } from "./job-pipeline";

/** A job's pipeline for the people who hire, with the query cache it reads through. */
export default function PipelineView() {
  return (
    <RoleCheck permission="recruiting.read" refusal="The pipeline is for HR, admins and hiring managers.">
      <QueryProvider>
        <JobPipeline />
      </QueryProvider>
    </RoleCheck>
  );
}
