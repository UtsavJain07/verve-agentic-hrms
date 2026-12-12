import Link from "next/link";
import { ArrowRight, Receipt } from "lucide-react";

import { Button } from "@/components/ui/button";
import { formatRupees, shareOf, toAmount } from "@/lib/payroll/money";
import { grossParts, summaryParts } from "@/lib/payroll/payslip";
import { financialYearOf, periodLabel, periodShortLabel } from "@/lib/payroll/period";
import type { PayslipSummaryView, PayslipView } from "@/lib/payroll/views";

import { PayDonut } from "./pay-donut";

interface PayslipListProps {
  /** Newest first, as the API lists them. */
  items: readonly PayslipSummaryView[];
  /** The newest payslip in full, for its donut; null until it has loaded (the donut then shows net and deductions only). */
  latest: PayslipView | null;
  /** Where a payslip opens; by default its own page. */
  hrefOf?: (item: PayslipSummaryView) => string;
}

function defaultHref(item: PayslipSummaryView): string {
  return `/app/payslips/${item.id}`;
}

/** The financial years of the payslips, newest first, each with its months. */
function byYear(items: readonly PayslipSummaryView[]): { fy: string; items: PayslipSummaryView[] }[] {
  const years = new Map<string, PayslipSummaryView[]>();
  for (const item of items) {
    const fy = financialYearOf(item.period);
    years.set(fy, [...(years.get(fy) ?? []), item]);
  }
  return [...years].map(([fy, months]) => ({ fy, items: months }));
}

/**
 * Someone's payslips: the latest as a donut of where its gross pay went,
 * then a card per month with the net pay and a small bar of its share of
 * gross, grouped by financial year.
 */
export function PayslipList({ items, latest, hrefOf = defaultHref }: PayslipListProps) {
  const newest = items[0];
  if (!newest) {
    return (
      <div
        className="flex flex-col items-center gap-3 rounded-card border border-dashed border-grout-strong px-6 py-14 text-center"
        data-testid="payslips-empty"
      >
        <Receipt aria-hidden className="size-8 text-fg-muted" />
        <h2 className="text-lg text-fg">No payslips yet</h2>
        <p className="max-w-prose text-md text-fg-muted">A payslip appears here once the month&apos;s payroll is finalized.</p>
      </div>
    );
  }
  const detail = latest && latest.id === newest.id ? latest : null;

  return (
    <div className="flex flex-col gap-10">
      <section aria-labelledby="latest-payslip" className="glaze flex flex-col gap-5 rounded-card p-5 sm:p-6" data-testid="latest-payslip">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div className="flex flex-col gap-1">
            <p className="eyebrow">Latest</p>
            <h2 id="latest-payslip" className="text-xl text-fg">
              {periodLabel(newest.period)}
            </h2>
          </div>
          <Button asChild variant="secondary">
            <Link href={hrefOf(newest)}>
              Open payslip
              <ArrowRight aria-hidden />
            </Link>
          </Button>
        </div>
        <PayDonut
          parts={detail ? grossParts(detail) : summaryParts(newest)}
          wholeLabel="Gross pay"
          caption={`Where ${periodLabel(newest.period)}'s gross pay went`}
          size="lg"
        >
          <span className="text-xs text-fg-muted">Net pay</span>
          <span className="text-lg font-semibold text-fg tabular-nums">{formatRupees(newest.net, { compact: true })}</span>
        </PayDonut>
      </section>

      {byYear(items).map((year) => (
        <section key={year.fy} aria-labelledby={`fy-${year.fy}`} className="flex flex-col gap-3">
          <h2 id={`fy-${year.fy}`} className="text-lg text-fg">
            Financial year {year.fy}
          </h2>
          <ul className="grid gap-grout sm:grid-cols-2 lg:grid-cols-3" data-testid="payslip-cards">
            {year.items.map((item, index) => (
              <li key={item.id}>
                <PeriodCard item={item} href={hrefOf(item)} index={index} />
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}

/** One month: its net pay, and a bar of how much of gross pay that is. */
function PeriodCard({ item, href, index }: { item: PayslipSummaryView; href: string; index: number }) {
  const gross = toAmount(item.gross);
  const share = gross > 0 ? Math.min(1, Math.max(0, toAmount(item.net) / gross)) : 0;
  return (
    <Link
      href={href}
      data-testid="payslip-card"
      data-period={item.period}
      className="group flex h-full flex-col gap-3 rounded-card border border-grout bg-surface-1 p-4 transition-colors duration-hover hover:border-grout-strong hover:bg-surface-2"
    >
      <span className="flex items-center justify-between gap-3">
        <span className="text-md text-fg">{periodShortLabel(item.period)}</span>
        <ArrowRight
          aria-hidden
          className="size-4 text-fg-muted transition-transform duration-hover group-hover:translate-x-0.5 motion-reduce:transition-none"
        />
      </span>
      <span className="flex flex-col">
        <span className="text-xs text-fg-muted">Net pay</span>
        <span className="text-2xl font-semibold text-fg tabular-nums">{formatRupees(item.net)}</span>
      </span>
      <span aria-hidden className="relative h-2 overflow-hidden rounded-chip bg-surface-3">
        <span
          className="grow-bar absolute inset-y-0 left-0 rounded-chip bg-terracotta"
          style={{ width: `${share * 100}%`, "--stagger": index }}
        />
      </span>
      <span className="text-sm text-fg-muted">
        {shareOf(item.net, item.gross)} of {formatRupees(item.gross)} gross; {formatRupees(item.deductions)} deducted
      </span>
    </Link>
  );
}
