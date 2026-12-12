import type { Metadata } from "next";

import { UsersAdmin } from "@/components/admin/users/users-admin";

export const metadata: Metadata = {
  title: "Users and roles",
};

/**
 * Users and roles, for admins: who may sign in and what each person's role
 * lets them do. The heading is prerendered; the list loads in the browser,
 * where it also checks the viewer's role.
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
      <UsersAdmin />
    </div>
  );
}
