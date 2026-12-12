import Link from "next/link";

import { profileTabHref } from "@/lib/people/profile-tabs";
import { getViewer } from "@/lib/server/viewer";

/**
 * Where pay goes, and where to change it: the bank details on your own
 * profile, where a new account goes to HR for approval. It reads the session
 * cookie, so the page renders it inside a Suspense boundary. Drawn on the
 * server, like the payslip page's way back, so its link reuses the app's
 * own link code instead of adding a copy to the page.
 */
export async function BankDetailsLink() {
  const employee = (await getViewer())?.employee;
  if (!employee) {
    return null;
  }
  return (
    <p className="max-w-prose text-md text-fg-muted">
      Pay goes to the account in{" "}
      <Link
        href={profileTabHref(employee.id, "private")}
        className="text-terracotta underline decoration-terracotta/40 underline-offset-4 hover:decoration-terracotta"
      >
        your bank details
      </Link>
      ; a change there goes to HR for approval.
    </p>
  );
}
