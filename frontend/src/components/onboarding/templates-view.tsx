"use client";

import { QueryProvider } from "@/components/providers/query-provider";
import { RoleCheck } from "@/components/session/role-check";

import { TemplateEditor } from "./template-editor";

/** The template editor for HR and admins, with the query cache it reads through. */
export default function TemplatesView() {
  return (
    <RoleCheck permission="employee.write" refusal="Checklist templates are kept by HR and admins.">
      <QueryProvider>
        <TemplateEditor />
      </QueryProvider>
    </RoleCheck>
  );
}
