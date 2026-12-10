import { Suspense } from "react";
import type { Metadata } from "next";

import { AuditLog } from "@/components/admin/audit/audit-log";
import { PermissionGate } from "@/components/admin/permission-gate";
import { TableSkeleton } from "@/components/admin/table-skeleton";

export const metadata: Metadata = {
  title: "Audit log",
};

/**
 * The audit log, for HR and admins. The heading is part of the prerendered
 * page; the permission check reads the session per request, and the log
 * itself loads in the browser.
 */
export default function AuditPage() {
  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-8">
      <header className="flex flex-col gap-3">
        <p className="eyebrow enter-rise">Admin</p>
        <h1 className="text-3xl text-fg">Audit log</h1>
        <p className="max-w-prose text-md text-fg-muted">
          Every change to people, departments and sign-ins, newest first: who made it, from where, and what it changed.
        </p>
      </header>
      <Suspense fallback={<TableSkeleton label="Loading the audit log" />}>
        <PermissionGate permission="audit.read" refusal="Only HR and admins can read the audit log.">
          <AuditLog />
        </PermissionGate>
      </Suspense>
    </div>
  );
}
