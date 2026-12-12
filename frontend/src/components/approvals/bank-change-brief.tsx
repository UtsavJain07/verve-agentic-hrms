import { Landmark, ShieldCheck } from "lucide-react";

import type { BankChangeSubjectView } from "@/lib/approvals/subjects";

/**
 * What a bank account change is about: the new account, masked as it is
 * kept, and what approving does. The requester and their reason are on the
 * card around it.
 */
export function BankChangeBrief({ subject, firstName }: { subject: BankChangeSubjectView; firstName: string }) {
  return (
    <section
      aria-labelledby="bank-brief-heading"
      className="flex flex-col gap-3 rounded-tile border border-grout bg-surface-2/60 p-4"
      data-testid="bank-change-brief"
    >
      <h3 id="bank-brief-heading" className="text-base font-medium text-fg">
        Bank account change
      </h3>
      <p className="flex items-center gap-2.5 text-md text-fg">
        <Landmark aria-hidden className="size-4 shrink-0 text-fg-muted" />
        <span>
          New account <span className="font-mono">{subject.accountMasked}</span>
        </span>
      </p>
      <p className="flex items-start gap-2 text-sm text-fg-muted">
        <ShieldCheck aria-hidden className="mt-0.5 size-3.5 shrink-0" />
        Approving sends {firstName}&apos;s pay to this account from the next payroll run. Only its last four digits are kept.
      </p>
    </section>
  );
}
