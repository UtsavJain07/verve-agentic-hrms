import { ChevronDown, Mail, MailOpen } from "lucide-react";

import { PageProblem } from "@/components/feedback/page-problem";
import { Badge } from "@/components/ui/badge";
import type { Email } from "@/lib/api/types";
import { TOPIC_LABELS } from "@/lib/notifications/topics";
import { formatCompanyTime } from "@/lib/people/timeline";
import { load, pageApi } from "@/lib/server/page-api";

import { CursorPager } from "../cursor-pager";

type SearchParams = Promise<Record<string, string | string[] | undefined>>;

const PAGE_SIZE = 25;

/**
 * The emails Verve would have sent, newest first, rendered on the server.
 * Each opens in place to show its text; nothing here needs a script.
 */
export async function EmailOutbox({ searchParams }: { searchParams: SearchParams }) {
  const [query, api] = await Promise.all([searchParams, pageApi()]);
  const cursor = typeof query.cursor === "string" ? query.cursor : undefined;
  const page = await load(api.GET("/admin/emails", { params: { query: { cursor, limit: PAGE_SIZE } } }));
  if (!page.ok) {
    return <PageProblem problem={page.problem} />;
  }
  const { items, next_cursor } = page.data;

  return (
    <section aria-labelledby="outbox-heading" className="flex flex-col gap-4">
      <h2 id="outbox-heading" className="sr-only">
        Emails
      </h2>
      {items.length === 0 ? (
        <p className="flex items-center gap-2.5 rounded-tile border border-dashed border-grout-strong px-4 py-6 text-md text-fg-muted">
          <MailOpen aria-hidden className="size-4" />
          No emails yet. They appear here as requests, decisions and reminders happen.
        </p>
      ) : (
        <ul className="flex flex-col gap-2">
          {items.map((email) => (
            <EmailRow key={email.id} email={email} />
          ))}
        </ul>
      )}
      <CursorPager href="/app/admin/emails" next={next_cursor} paged={cursor !== undefined} />
    </section>
  );
}

function EmailRow({ email }: { email: Email }) {
  return (
    <li className="rounded-tile border border-grout bg-surface-1" data-testid="outbox-email">
      <details className="group">
        <summary className="flex min-h-14 cursor-pointer list-none flex-wrap items-center gap-x-4 gap-y-1 px-4 py-3 [&::-webkit-details-marker]:hidden">
          <Mail aria-hidden className="size-4 shrink-0 text-fg-muted" />
          <span className="min-w-0 flex-1 text-md font-medium text-fg">{email.subject}</span>
          <Badge>{TOPIC_LABELS[email.kind]}</Badge>
          <span className="text-sm text-fg-muted">To {email.to_address}</span>
          <span className="text-sm text-fg-muted">{formatCompanyTime(email.created_at)}</span>
          <ChevronDown aria-hidden className="size-4 shrink-0 text-fg-muted transition-transform duration-ui group-open:rotate-180 motion-reduce:transition-none" />
        </summary>
        <pre className="border-t border-grout px-4 py-3 font-sans text-md whitespace-pre-wrap text-fg">{email.body_text}</pre>
      </details>
    </li>
  );
}
