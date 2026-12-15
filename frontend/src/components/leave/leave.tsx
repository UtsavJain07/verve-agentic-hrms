"use client";

import { useRef, useState } from "react";
import dynamic from "next/dynamic";
import { usePrefetchInfiniteQuery, useQueries, useQuery } from "@tanstack/react-query";
import { CalendarPlus } from "lucide-react";

import { InlineProblem } from "@/components/feedback/inline-problem";
import { Button } from "@/components/ui/button";
import type { Holiday } from "@/lib/api/types";
import { balancesOptions, myRequestsOptions } from "@/lib/leave/queries";
import { yearOf } from "@/lib/time/calendar";
import { holidaysOptions, useApiClock, type ApiClock } from "@/lib/time/queries";

import { BalanceCards } from "./balance-cards";
import { LeaveSkeleton } from "./leave-skeleton";
import { MyRequests } from "./my-requests";

/* The apply drawer, with its range picker and live preview, loads when first opened. */
const loadApplyDrawer = () => import("./apply-drawer");
const ApplyDrawer = dynamic(loadApplyDrawer, { ssr: false });

export function Leave() {
  const clock = useApiClock();
  if (clock.isPending) {
    return <LeaveSkeleton />;
  }
  if (clock.isError) {
    return <InlineProblem error={clock.error} onRetry={() => void clock.refetch()} />;
  }
  return <LeaveFor clock={clock.data} />;
}

/** This year's and next year's holidays of the person's office, by date. */
function useHolidays(today: string): Map<string, Holiday> {
  const year = yearOf(today);
  const results = useQueries({ queries: [holidaysOptions(year), holidaysOptions(year + 1)] });
  const holidays = new Map<string, Holiday>();
  for (const result of results) {
    for (const holiday of result.data ?? []) {
      holidays.set(holiday.date, holiday);
    }
  }
  return holidays;
}

function LeaveFor({ clock }: { clock: ApiClock }) {
  const balances = useQuery(balancesOptions());
  // The requests are read alongside the balances, not after them.
  usePrefetchInfiniteQuery(myRequestsOptions());
  const holidays = useHolidays(clock.today);
  const [applying, setApplying] = useState(false);
  const applyButton = useRef<HTMLButtonElement>(null);

  // How tall the balances are (and whether the other kinds of leave get a row of their own) is
  // known only once they arrive. Drawn earlier, "Your requests" below them would jump when they
  // settled, so the page keeps its skeleton until then.
  if (balances.isPending) {
    return <LeaveSkeleton />;
  }

  return (
    <div className="flex flex-col gap-10">
      <section aria-labelledby="balances-heading" className="flex flex-col gap-grout">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div className="flex flex-col gap-1">
            <h2 id="balances-heading" className="text-xl text-fg">
              Your balances
            </h2>
            <p className="text-md text-fg-muted">Days left of each kind of leave this year.</p>
          </div>
          <Button
            ref={applyButton}
            size="lg"
            onClick={() => setApplying(true)}
            onPointerEnter={() => void loadApplyDrawer()}
            onFocus={() => void loadApplyDrawer()}
          >
            <CalendarPlus aria-hidden />
            Apply for leave
          </Button>
        </div>
        {balances.isError ? (
          <InlineProblem error={balances.error} onRetry={() => void balances.refetch()} />
        ) : (
          <BalanceCards balances={balances.data.items} />
        )}
      </section>

      <MyRequests clock={clock} holidays={holidays} />

      {applying && (
        <ApplyDrawer
          today={clock.today}
          holidays={holidays}
          balances={balances.data?.items ?? []}
          onClose={() => setApplying(false)}
          returnFocus={applyButton}
        />
      )}
    </div>
  );
}
