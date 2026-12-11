import { Suspense } from "react";
import type { Metadata } from "next";

import { EmailOutbox } from "@/components/admin/emails/email-outbox";
import { PermissionGate } from "@/components/admin/permission-gate";
import { TableSkeleton } from "@/components/admin/table-skeleton";

export const metadata: Metadata = {
  title: "Email outbox",
};

type SearchParams = Promise<Record<string, string | string[] | undefined>>;

/** The emails Verve would have sent, for admins. In this demo nothing ever leaves the outbox. */
export default function EmailOutboxPage({ searchParams }: { searchParams: SearchParams }) {
  return (
    <div className="mx-auto flex max-w-5xl flex-col gap-8">
      <header className="flex flex-col gap-3">
        <p className="eyebrow enter-rise">Admin</p>
        <h1 className="text-3xl text-fg">Email outbox</h1>
        <p className="max-w-prose text-md text-fg-muted">
          Every email Verve would have sent, newest first. This is a demo outbox: nothing ever leaves it.
        </p>
      </header>
      <Suspense fallback={<TableSkeleton label="Loading the outbox" />}>
        <PermissionGate permission="admin.emails" refusal="Only admins can read the email outbox.">
          <EmailOutbox searchParams={searchParams} />
        </PermissionGate>
      </Suspense>
    </div>
  );
}
