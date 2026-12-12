import type { Metadata } from "next";

import { AuditLog } from "@/components/admin/audit/audit-log";

export const metadata: Metadata = {
  title: "Audit log",
};

/**
 * The audit log, for HR and admins. The heading is part of the prerendered
 * page; the log itself loads in the browser, where it also checks the
 * viewer's role.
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
      <AuditLog />
    </div>
  );
}
