"use client";

import { useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { ArrowUpRight, LoaderCircle, Lock, ShieldAlert } from "lucide-react";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { useViewer } from "@/components/session/viewer-provider";
import { Button } from "@/components/ui/button";
import { problemStatus } from "@/lib/api/request";
import type { PayslipsPage } from "@/lib/api/types";
import { redirectToSignIn } from "@/lib/auth/sign-in-redirect";
import { payslipOf, payslipSummaryOf } from "@/lib/payroll/map";
import { payrollFailureText } from "@/lib/payroll/problems";
import { payslipOptions, payslipsOptions, readPayslipsWithReason } from "@/lib/payroll/queries";
import { profileTabHref } from "@/lib/people/profile-tabs";

import { BreakGlassPrompt } from "./break-glass-prompt";
import { PayslipList } from "./payslip-list";
import { PayslipsSkeleton } from "./payslips-skeleton";

/**
 * Payslips: your own, or with `?employee=` someone else's (HR; admins after
 * giving a reason). Managers cannot read their team's pay, and the API says
 * so; the page then explains it.
 */
export function Payslips() {
  const viewer = useViewer();
  const employee = useSearchParams().get("employee") || null;
  const own = employee === null || employee === viewer.employee?.id;
  if (!own && viewer.role === "admin") {
    return <ReadWithReason key={employee} employee={employee} />;
  }
  return <PayslipsOf employee={own ? null : employee} />;
}

function PayslipsOf({ employee }: { employee: string | null }) {
  const list = useInfiniteQuery(payslipsOptions(employee ? { employee } : {}));
  const items = list.data?.pages.flatMap((page) => page.items) ?? [];
  const newest = items[0];
  // The newest payslip in full, for its donut of where gross pay went.
  const latest = useQuery({ ...payslipOptions(newest?.id ?? ""), enabled: newest !== undefined });

  if (list.isPending) {
    return <PayslipsSkeleton />;
  }
  if (list.isError) {
    return problemStatus(list.error) === 403 ? <Private /> : <InlineProblem error={list.error} onRetry={() => void list.refetch()} />;
  }

  return (
    <div className="flex flex-col gap-6" data-testid="payslips">
      {employee && <Whose employee={employee} name={newest?.employee_name ?? null} />}
      <PayslipList items={items.map(payslipSummaryOf)} latest={latest.data ? payslipOf(latest.data) : null} />
      {list.hasNextPage && (
        <Button type="button" variant="secondary" className="self-start" disabled={list.isFetchingNextPage} onClick={() => void list.fetchNextPage()}>
          {list.isFetchingNextPage && <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" />}
          Show older payslips
        </Button>
      )}
    </div>
  );
}

type Read = { pages: PayslipsPage[]; reason: string } | null;

/**
 * An admin reading someone's payslips: first the reason, then the list. The
 * reason stays in memory for "Show older payslips" (the same read), and is
 * never put in the address.
 */
function ReadWithReason({ employee }: { employee: string }) {
  const [read, setRead] = useState<Read>(null);
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);

  async function fetchPage(reason: string, cursor: string | null) {
    setPending(true);
    setFailure(null);
    try {
      const page = await readPayslipsWithReason(employee, reason, cursor);
      setRead((done) => ({ reason, pages: cursor === null || done === null ? [page] : [...done.pages, page] }));
    } catch (error) {
      if (problemStatus(error) === 401) {
        redirectToSignIn();
      }
      setFailure(payrollFailureText(error));
    } finally {
      setPending(false);
    }
  }

  if (read === null) {
    return (
      <BreakGlassPrompt
        intro="Payslips are private to each person and HR."
        submitLabel="Read payslips and record why"
        pending={pending}
        failure={failure}
        onSubmit={(reason) => void fetchPage(reason, null)}
      />
    );
  }

  const items = read.pages.flatMap((page) => page.items);
  const next = read.pages.at(-1)?.next_cursor ?? null;
  return (
    <div className="flex flex-col gap-6" data-testid="payslips">
      <p role="status" className="flex items-start gap-2.5 rounded-tile border border-marigold/45 bg-marigold/10 px-3 py-2.5 text-md text-fg">
        <ShieldAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-marigold" />
        This read was recorded in the audit log with your reason. Opening a payslip asks for a reason again.
      </p>
      <Whose employee={employee} name={items[0]?.employee_name ?? null} />
      <PayslipList items={items.map(payslipSummaryOf)} latest={null} />
      {failure && (
        <p role="alert" className="text-md text-fg">
          {failure}
        </p>
      )}
      {next && (
        <Button type="button" variant="secondary" className="self-start" disabled={pending} onClick={() => void fetchPage(read.reason, next)}>
          {pending && <LoaderCircle aria-hidden className="animate-spin motion-reduce:animate-none" />}
          Show older payslips
        </Button>
      )}
    </div>
  );
}

/** Whose payslips these are, with the way to their profile. */
function Whose({ employee, name }: { employee: string; name: string | null }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-3">
      <h2 className="text-xl text-fg">{name ? `Payslips of ${name}` : "Payslips of this person"}</h2>
      <Button asChild variant="ghost" size="sm">
        <Link href={profileTabHref(employee, "job")}>
          <ArrowUpRight aria-hidden />
          Open the profile
        </Link>
      </Button>
    </div>
  );
}

function Private() {
  return (
    <p className="flex items-start gap-2.5 rounded-tile border border-grout-strong bg-surface-1 px-4 py-3 text-md text-fg-muted" data-testid="payslips-private">
      <Lock aria-hidden className="mt-0.5 size-4 shrink-0" />
      Payslips are private: only the person and HR can read them.
    </p>
  );
}
