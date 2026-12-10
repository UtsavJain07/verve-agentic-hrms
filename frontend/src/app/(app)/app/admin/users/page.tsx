import { Suspense } from "react";
import type { Metadata } from "next";

import { PermissionGate } from "@/components/admin/permission-gate";
import { TableSkeleton } from "@/components/admin/table-skeleton";
import { UsersAdmin } from "@/components/admin/users/users-admin";

export const metadata: Metadata = {
  title: "Users and roles",
};

/**
 * Users and roles, for admins: who may sign in and what each person's role
 * lets them do. The heading is prerendered; the permission check reads the
 * session per request, and the list loads in the browser.
 */
export default function UsersPage() {
  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-8">
      <header className="flex flex-col gap-3">
        <p className="eyebrow enter-rise">Admin</p>
        <h1 className="text-3xl text-fg">Users and roles</h1>
        <p className="max-w-prose text-md text-fg-muted">
          Who can sign in to Verve and what each person may do. Blocking someone ends their sessions at once.
        </p>
      </header>
      <Suspense fallback={<TableSkeleton label="Loading users" />}>
        <PermissionGate permission="admin.users" refusal="Only admins manage users and their roles.">
          <UsersAdmin />
        </PermissionGate>
      </Suspense>
    </div>
  );
}
